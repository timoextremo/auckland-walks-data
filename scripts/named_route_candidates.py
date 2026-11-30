#!/usr/bin/env python3
"""Candidate route measurements only. No access/closure/completion inference.
Public data only; no spreadsheet data, home location, or personal GPS.
"""
import json, re, unicodedata, pathlib, time
from datetime import datetime, timezone
import requests
from pyproj import Transformer
from shapely.geometry import LineString
from shapely.ops import unary_union, linemerge

DOC="https://services1.arcgis.com/3JjYDyG3oajxU6HO/arcgis/rest/services/DOC_Walking_Experiences/FeatureServer/1"
# Public regional envelopes: west, south, east, north; deliberately broad enough
# to include the entire named island/park, not anyone's private address.
REGIONS={
 "Aotea": ((175.24,-36.36,175.57,-35.96),["onepoto","wairarapa","line w","te ahumata","withey","south fork","island bay","dolphin bay","ross bay"]),
 "Kawau": ((174.77,-36.49,174.95,-36.37),["coppermine","copper mine","schoolhouse bay","dispute cove","coach road"]),
 "Motuora": ((174.77,-36.54,174.83,-36.48),["still bay","macrocarpa bay","northern loop","motuora"]),
 "Rangitoto": ((174.83,-36.83,174.93,-36.74),["islington bay","wilson park","summit track"]),
 "Tiritiri": ((174.86,-36.63,174.93,-36.57),["ridge road","ridge track","ngati paoa","northeast bay","north east bay","east coast","island loop","kawerau","wattle","hobbs beach"]),
 "Waitawa": ((175.12,-36.99,175.24,-36.89),["pawhetau","valley loop","valley track","te aroaro","mataitai bay","waitawa bay","farm track"]),
 "Tawharanui": ((174.78,-36.41,174.95,-36.34),["mystery walk","ecology trail"]),
 "Symonds Street Cemetery": ((174.755,-36.867,174.778,-36.848),["hobson walk","bishop selwyn","waiparuru","rose trail"])
}
session=requests.Session()
session.headers.update({"User-Agent":"AucklandWalks/1.0 (bounded public geometry audit; noncommercial)"})
tx=Transformer.from_crs(4326,2193,always_xy=True)
def norm(x):
    return " ".join(re.sub(r"[^a-z0-9]+"," ",unicodedata.normalize("NFKD",str(x)).encode("ascii","ignore").decode().lower()).split())
def relevant(x,terms): return any(norm(t) in norm(x) for t in terms)
def get_json(url,params):
    resp=session.get(url,params=params,timeout=45)
    resp.raise_for_status()
    d=resp.json()
    if "error" in d: raise RuntimeError(str(d["error"]))
    return d
def line_metrics(paths, geographic=False):
    ls=[]
    for path in paths:
        pts=[(float(p[0]),float(p[1])) for p in path if len(p)>=2]
        if geographic: pts=[tx.transform(*p) for p in pts]
        if len(pts)>=2: ls.append(LineString(pts))
    if not ls:return None
    u=unary_union(ls)
    merged=linemerge(u) if u.geom_type=="MultiLineString" else u
    parts=list(merged.geoms) if merged.geom_type=="MultiLineString" else [merged]
    return {"unique_line_m":round(u.length,1),"sum_input_m":round(sum(l.length for l in ls),1),
      "merged_parts":len(parts),"closed_parts":sum(p.is_ring for p in parts),
      "endpoint_gaps_m":[round(p.boundary.distance(q.boundary),1) for p,q in zip(parts,parts[1:]) if not p.is_ring and not q.is_ring][:12],
      "endpoints_nztm":[[list(p.coords[0]),list(p.coords[-1])] for p in parts if p.geom_type=="LineString"][:25]}
def doc_region(box,terms):
    params={"where":"1=1","geometry":",".join(map(str,box)),"geometryType":"esriGeometryEnvelope","inSR":4326,
       "spatialRel":"esriSpatialRelIntersects","outFields":"OBJECTID,name,introduction,walkingAndTrampingWebPage,completionTime,hasAlerts,dateLoadedToGIS",
       "returnGeometry":"true","outSR":2193,"f":"json","resultRecordCount":200,"resultOffset":0}
    feats=[]
    for _ in range(10):
        d=get_json(DOC+"/query",params); items=d.get("features")
        if not isinstance(items,list): raise RuntimeError("Missing features")
        feats+=items
        if not d.get("exceededTransferLimit"):break
        if not items:raise RuntimeError("Empty page with transfer limit")
        params["resultOffset"]+=len(items)
    else:raise RuntimeError("DOC page cap exceeded")
    rows=[]
    for f in feats:
        a=f.get("attributes",{})
        # Keep every local feature for review: combined names may hide target routes.
        rows.append({"attrs":a,"name_match":relevant(a.get("name",""),terms),"metrics":line_metrics(f.get("geometry",{}).get("paths",[]))})
    return {"feature_count":len(feats),"features":rows}
def osm_region(box,terms):
    # One named-way/relation request per region. All coordinates are public.
    w,s,e,n=box
    # Search only geographic region and named walking route candidates.
    def rx(t):
        x=norm(t)
        return "".join({"a":"[aā]","e":"[eē]","i":"[iī]","o":"[oō]","u":"[uū]"," ":"[ _-]*"}.get(c,re.escape(c)) for c in x)
    pattern="|".join(rx(t) for t in terms)
    bbox=f"{s},{w},{n},{e}"
    query=f'[out:json][timeout:35];(way["highway"]["name"~"{pattern}",i]({bbox});relation["route"~"hiking|foot|walking"]["name"~"{pattern}",i]({bbox}););out tags geom;'
    data=get_json("https://overpass-api.de/api/interpreter",{"data":query})
    if data.get("remark"):raise RuntimeError(data["remark"])
    if not isinstance(data.get("elements"),list):raise RuntimeError("Missing OSM elements")
    rows=[]
    for el in data["elements"]:
        tags=el.get("tags",{})
        ways=[el] if el["type"]=="way" else [m for m in el.get("members",[]) if m.get("type")=="way"]
        paths=[[(p["lon"],p["lat"]) for p in w.get("geometry",[]) if "lon" in p and "lat" in p] for w in ways]
        rows.append({"type":el["type"],"id":el["id"],"name":tags.get("name"),"tags":{k:tags[k] for k in ["highway","route","access","foot","surface","oneway"] if k in tags},"metrics":line_metrics(paths,True)})
    return {"element_count":len(rows),"features":rows}
def main():
    import argparse
    ap=argparse.ArgumentParser(); ap.add_argument("--region",choices=list(REGIONS));ap.add_argument("--self-test",action="store_true");args=ap.parse_args()
    if args.self_test:
        m=line_metrics([[(0,0),(3,4)],[(3,4),(6,8)]])
        assert m["unique_line_m"]==10 and m["merged_parts"]==1
        m=line_metrics([[(0,0),(3,4)],[(3,4),(0,0)]])
        assert m["unique_line_m"]==5 and m["sum_input_m"]==10
        assert relevant("Ngāti Paoa Track",["ngati paoa"])
        print("SELF_TEST_OK");return
    box,terms=REGIONS[args.region]
    result={"region":args.region,"queried_utc":datetime.now(timezone.utc).isoformat(),"sources":{},"errors":{},"caution":"Candidate line lengths only, not return or loop estimates. Exact route endpoints, disconnected sections, direction and access require independent review."}
    try:
        control=get_json(DOC+"/query",{"where":"1=1","returnCountOnly":"true","f":"json"})
        if not isinstance(control.get("count"),int) or control["count"]<=0:raise RuntimeError("DOC source health check failed")
        result["sources"]["DOC"]=doc_region(box,terms)
    except Exception as e:result["errors"]["DOC"]=f"{type(e).__name__}: {e}"
    try:result["sources"]["OSM"]=osm_region(box,terms)
    except Exception as e:result["errors"]["OSM"]=f"{type(e).__name__}: {e}"
    path=pathlib.Path("named-route-candidates.json")
    path.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print("REGION_RESULT="+json.dumps(result,separators=(",",":")),flush=True)
    if not result["sources"]:raise SystemExit(1)
if __name__=="__main__":main()
