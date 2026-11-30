#!/usr/bin/env python3
"""Final bounded public map topology audit. Candidate geometry, not access advice."""
import argparse, json, math, time, heapq, pathlib, unicodedata, xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
import requests
from pyproj import Transformer
# WGS84 public trail localities only. No private or user-location input.
REGIONS={
 "Aotea":[("Kaiaraara", (175.365,-36.207,175.402,-36.172)),("Te Ahumata",(175.410,-36.260,175.451,-36.228))],
 "Kawau":[("Historic Reserve",(174.808,-36.444,174.842,-36.419))],
 "Motuora":[("Island",(174.780,-36.520,174.807,-36.495))],
 "Rangitoto":[("Inland corridor",(174.851,-36.814,174.906,-36.766))],
 "Tiritiri":[("Island",(174.872,-36.615,174.906,-36.585))],
 "Waitawa":[("Park",(175.125,-36.952,175.153,-36.930))],
 "Tawharanui":[("Anchor Bay",(174.824,-36.382,174.854,-36.358))],
 "Symonds Street Cemetery":[("Cemetery",(174.759,-36.862,174.772,-36.850))]
}
session=requests.Session()
session.headers.update({"User-Agent":"AucklandWalks/1.0 (small public walking network geometry research)"})
tx=Transformer.from_crs(4326,2193,always_xy=True)
def norm(s):return unicodedata.normalize("NFKD",s or "").encode("ascii","ignore").decode().lower()
def tags(el):return {x.attrib["k"]:x.attrib["v"] for x in el.findall("tag")}
def fetch(box,city=False):
    # Tighter city tiles to avoid 50k-node limit; cap requests per locality.
    w,s,e,n=box; step=.007 if city else .019
    nx=math.ceil((e-w)/step);ny=math.ceil((n-s)/step)
    if nx*ny>12:raise RuntimeError("Tile cap exceeded")
    nodes={};ways={};errors=[]
    for i in range(nx):
        for j in range(ny):
            b=(w+(e-w)*i/nx,s+(n-s)*j/ny,w+(e-w)*(i+1)/nx,s+(n-s)*(j+1)/ny)
            try:
                r=session.get("https://api.openstreetmap.org/api/0.6/map",params={"bbox":",".join(f"{v:.7f}" for v in b)},timeout=25)
                r.raise_for_status()
                if len(r.content)>12000000:raise RuntimeError("Oversized tile")
                root=ET.fromstring(r.content)
                for z in root.findall("node"):nodes[z.attrib["id"]]=z
                for z in root.findall("way"):ways[z.attrib["id"]]=z
            except Exception as exc:errors.append({"bbox":b,"error":str(exc)[:200]})
            time.sleep(.5)
    return nodes,ways,errors,nx*ny
def graph_data(nodes,ways,box):
    xy={k:tx.transform(float(v.attrib["lon"]),float(v.attrib["lat"])) for k,v in nodes.items()}
    adj=defaultdict(list); feats=[]; skipped=0
    allowed={"path","footway","track","steps","pedestrian","unclassified","service","residential","living_street","tertiary","secondary"}
    for k,w in ways.items():
        t=tags(w)
        if t.get("highway") not in allowed and t.get("man_made")!="pier":continue
        if t.get("area")=="yes" or t.get("foot") in {"no","private"} or t.get("access") in {"private","no","agricultural","forestry"} or t.get("construction") or t.get("highway")=="construction":continue
        ids=[p.attrib["ref"] for p in w.findall("nd")]
        if len(ids)<2 or any(i not in xy for i in ids):skipped+=1;continue
        dist=0
        for a,b in zip(ids,ids[1:]):
            m=math.dist(xy[a],xy[b]);dist+=m
            adj[a].append((b,m,k));adj[b].append((a,m,k))
        feats.append({"id":k,"name":t.get("name",""),"m":round(dist,1),"start":ids[0],"end":ids[-1],"nodes":ids,"tags":{k:t[k] for k in ("highway","man_made","foot","access","surface","bridge","ford") if k in t}})
    landmarks=[]
    for k,n in nodes.items():
        t=tags(n);name=t.get("name","")
        if name and (t.get("tourism") or t.get("historic") or t.get("natural") or t.get("amenity") in {"parking","grave_yard"} or t.get("man_made") or any(x in norm(name) for x in ["wharf","lighthouse","lookout","track","bay","hut","junction","cemetery","car park"])):
            lon,lat=float(n.attrib["lon"]),float(n.attrib["lat"])
            if box[0] <= lon <= box[2] and box[1] <= lat <= box[3]:
                landmarks.append({"id":k,"name":name,"xy":xy[k]})
    return xy,adj,feats,landmarks,skipped
def shortest(adj,a,b):
    q=[(0,a)];dist={a:0};prev={}
    while q:
        cost,node=heapq.heappop(q)
        if cost!=dist.get(node):continue
        if node==b:
            ids=[];cur=b
            while cur!=a:
                parent,way=prev[cur];ids.append(way);cur=parent
            return cost,list(dict.fromkeys(reversed(ids)))
        for nxt,m,w in adj[node]:
            v=cost+m
            if v<dist.get(nxt,float("inf")):
                dist[nxt]=v;prev[nxt]=(node,w);heapq.heappush(q,(v,nxt))
    return None
def via(xy,adj,points):
    snaps=[]
    for p in points:
        if not adj:return {"error":"empty graph"}
        n=min(adj,key=lambda n:math.dist(xy[n],p));gap=math.dist(xy[n],p)
        snaps.append({"node":n,"gap_m":round(gap,1)})
    if any(s["gap_m"]>25 for s in snaps):return {"error":"waypoint >25m from eligible mapped node","snaps":snaps}
    legs=[]
    for a,b in zip(snaps,snaps[1:]):
        result=shortest(adj,a["node"],b["node"])
        if result is None:return {"error":"disconnected mapped graph","snaps":snaps,"legs":legs}
        legs.append({"m":round(result[0],1),"ways":result[1]})
    return {"m":round(sum(l["m"] for l in legs),1),"snaps":snaps,"legs":legs,"caution":"Mapped shortest legs through fixed waypoints, not automatically the official route. Snap gaps not counted; inspect named way IDs and restrictions."}
def candidates(region,xy,adj,landmarks):
    if region=="Rangitoto":
        # Prior OSM named Islington Bay Road endpoints and exact public wharf POI nodes.
        return {"inland_wharf_to_wharf":via(xy,adj,[(1766142.2908,5924682.1435),(1766053.6174,5924948.9221),(1766229.6844,5925028.5114),(1768411.3379,5927785.1587),(1769073.1045,5928157.0009),(1769109.2983,5928018.9894)])}
    if region=="Tiritiri":
        lights=[p for p in landmarks if "lighthouse" in norm(p["name"])]
        if not lights:return {"error":"No named lighthouse node; inspect mapped graph"}
        light=min(lights,key=lambda p:math.dist(p["xy"],(1769684.56,5947224.36)))["xy"]
        wharf=(1768855.9202,5947189.6651)
        # Ridge junction and named track anchors recovered in pass 2.
        kaw=(1768966.8984,5947924.1879); north=(1768292.2868,5948832.9041)
        east=(1768648.3613,5948394.3561)
        northern=[(1768446.8474,5948120.8882),north,(1768270.7953,5948656.3028),east,(1769583.2745,5947560.8498),light]
        return {"ridge_candidate":via(xy,adj,[kaw,light]),"combined_east_candidate":via(xy,adj,[kaw]+northern),"island_loop_candidate":via(xy,adj,[wharf,(1768745.2123,5947630.6132),kaw]+northern+[(1769538.0170,5947192.8896),(1769025.4789,5947191.9020),wharf])}
    return {}
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--region",choices=list(REGIONS));ap.add_argument("--self-test",action="store_true");a=ap.parse_args()
    if a.self_test:
        g={"a":[("b",3,"x")],"b":[("a",3,"x"),("c",4,"y")],"c":[("b",4,"y")]}
        assert shortest(g,"a","c")== (7,["x","y"])
        assert shortest(g,"a","z") is None
        assert via({"a":(0,0),"b":(3,0),"c":(7,0)},g,[(0,0),(7,0)])["m"]==7
        print("SELF_TEST_OK");return
    out={"region":a.region,"queried_utc":datetime.now(timezone.utc).isoformat(),"localities":[]}
    full=[]
    for label,box in REGIONS[a.region]:
        nodes,ways,errors,tiles=fetch(box,a.region=="Symonds Street Cemetery")
        xy,adj,feats,landmarks,skipped=graph_data(nodes,ways,box)
        routes=candidates(a.region,xy,adj,landmarks) if not errors else {"error":"partial tile retrieval; no endpoint routing"}
        result={"label":label,"box":box,"tiles":tiles,"tile_errors":errors,"graph_nodes":len(adj),"ways":len(feats),"unnamed_ways":sum(not f["name"] for f in feats),"incomplete_ways_skipped":skipped,"landmarks":landmarks[:60],"named_features":[{k:v for k,v in f.items() if k!="nodes"} for f in feats if f["name"]][:100],"candidates":routes}
        out["localities"].append(result)
        full.append({"summary":result,"ways":feats,"nztm_nodes":{n:xy[n] for n in adj}})
    pathlib.Path("named-route-candidates.json").write_text(json.dumps({"summary":out,"graphs":full}),encoding="utf-8")
    print("TARGETED_RESULT="+json.dumps(out,separators=(",",":")),flush=True)
    if all(x["graph_nodes"]==0 for x in out["localities"]):raise SystemExit("No eligible graph retrieved")
if __name__=="__main__":main()
