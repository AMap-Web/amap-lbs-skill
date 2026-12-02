"""Mutually exclusive browser map loaders; analysis coordinates stay untouched."""
from __future__ import annotations

import base64
import hashlib
import html
import re
from urllib.parse import urlsplit

from .common import SkillError


DIRECT_JSAPI_NOTICE = "此 HTML 内含高德 JSAPI 浏览器 Key 和安全密钥，仅供自己查看。请勿转发、上传共享空间或公开发布。"


LEAFLET_JS = "https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js"
LEAFLET_CSS = "https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css"
LEAFLET_JS_INTEGRITY = "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="
LEAFLET_CSS_INTEGRITY = "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="


# These functions return new coordinate pairs. Inverting GCJ-02 is an iterative
# display approximation, not a replacement for the original analysis geometry.
_COORDINATES = r"""
  function outsideChina(lng,lat){return lng<72.004||lng>137.8347||lat<0.8293||lat>55.8271;}
  function wgs84ToGcj02(point){
    const lng=point[0],lat=point[1],pi=Math.PI;
    if(outsideChina(lng,lat))return [lng,lat];
    const x=lng-105,y=lat-35;
    let dy=-100+2*x+3*y+.2*y*y+.1*x*y+.2*Math.sqrt(Math.abs(x));
    dy+=(20*Math.sin(6*x*pi)+20*Math.sin(2*x*pi))*2/3;
    dy+=(20*Math.sin(y*pi)+40*Math.sin(y*pi/3))*2/3;
    dy+=(160*Math.sin(y*pi/12)+320*Math.sin(y*pi/30))*2/3;
    let dx=300+x+2*y+.1*x*x+.1*x*y+.1*Math.sqrt(Math.abs(x));
    dx+=(20*Math.sin(6*x*pi)+20*Math.sin(2*x*pi))*2/3;
    dx+=(20*Math.sin(x*pi)+40*Math.sin(x*pi/3))*2/3;
    dx+=(150*Math.sin(x*pi/12)+300*Math.sin(x*pi/30))*2/3;
    const rad=lat*pi/180,sin=Math.sin(rad),magic=1-.00669342162296594323*sin*sin;
    const root=Math.sqrt(magic),a=6378245;
    return [lng+dx*180/(a/root*Math.cos(rad)*pi),
            lat+dy*180/((a*(1-.00669342162296594323))/(magic*root)*pi)];
  }
  function gcj02ToWgs84(point){
    if(outsideChina(point[0],point[1]))return [point[0],point[1]];
    let estimate=[point[0],point[1]];
    for(let i=0;i<10;i++){
      const shifted=wgs84ToGcj02(estimate),dx=shifted[0]-point[0],dy=shifted[1]-point[1];
      estimate=[estimate[0]-dx,estimate[1]-dy];
      if(Math.max(Math.abs(dx),Math.abs(dy))<1e-8)break;
    }
    return estimate;
  }
  function displayCoordinate(point){
    if(payload.coordinateSystem===payload.config.coordinateSystem)return [point[0],point[1]];
    return payload.coordinateSystem==='gcj02'?gcj02ToWgs84(point):wgs84ToGcj02(point);
  }
"""

_COMMON = r"""(() => {
  'use strict';
  const payload=JSON.parse(document.getElementById('map-data').textContent);
  const status=document.getElementById('map-status'),container=document.getElementById('online-map');
  const fallback=document.getElementById('offline-map');
  const roadMap=payload.mapTheme==='road';
  function setFallback(show){if(fallback)fallback.hidden=!show;}
  if(!payload.geometry.features.length&&!payload.center){
    status.textContent='此结果不含可展示的坐标，请查看结果预览和完整数据文件。';return;
  }
  let failed=false,map=null,timer=null;
  function fail(reason){
    if(failed)return;failed=true;clearTimeout(timer);
    if(map){try{payload.config.mode==='leaflet'?map.remove():map.destroy();}catch(_){} }
    container.classList.add('hidden');setFallback(true);status.textContent=reason+'；当前仅显示无底图边界示意。';
  }
  const coordinateNote=payload.coordinateSystem===payload.config.coordinateSystem?
    '原始坐标直接展示。':'仅对底图展示副本转换坐标（近似），原始数据和离线边界保持原坐标。';
"""

_LEAFLET = r"""
  if(payload.config.requiresReferer&&!['http:','https:'].includes(window.location.protocol)){
    status.textContent='OpenStreetMap 需要网页来源；请通过本地预览地址打开此 HTML。当前保留无底图边界示意。';return;
  }
  let cssReady=false,scriptReady=false;
  function initialize(){
    if(!cssReady||!scriptReady||failed)return;
    clearTimeout(timer);
    if(!window.L){fail('Leaflet 地图库不可用');return;}
    try{
      container.classList.remove('hidden');
      map=L.map('online-map',{zoomControl:true, ...(roadMap?{zoomSnap:.25}:{})});
      const layers=L.featureGroup().addTo(map);
      const drawn=[];
      L.geoJSON(payload.geometry,{
        coordsToLatLng:point=>{const p=displayCoordinate(point);return L.latLng(p[1],p[0]);},
        pointToLayer:(f,latlng)=>L.circleMarker(latlng,{radius:5,color:'#fff',weight:1,fillColor:f.properties.color||'#1677ff',fillOpacity:1}),
        style:feature=>{const c=feature.properties.color;return {color:c||'#1677ff',weight:feature.properties.weight||(c?3:2),fillColor:c||'#1677ff',fillOpacity:c ? .65 : .2,opacity:roadMap ? .90 : 1,fillRule:'evenodd'}; },
        onEachFeature:(feature,layer)=>{
          const {label,detail}=feature.properties;
          const node=document.createElement('span');node.textContent=[label,detail].filter(Boolean).join(' · ');
          if(label||detail)layer.bindPopup(node);
          drawn.push([layer,node]);
        }
      }).addTo(layers);
      if(payload.metrics){
        const apply=values=>drawn.forEach(([layer,node],i)=>{
          const {color,label,detail}=values[i];
          if(layer.setStyle)layer.setStyle(layer instanceof L.CircleMarker?{fillColor:color}:{color,fillColor:color});
          node.textContent=[label,detail].filter(Boolean).join(' · ');
        });
        document.addEventListener('qianyu-map-metric',event=>apply(event.detail));
        if(window.qianyuMetricValues)apply(window.qianyuMetricValues);
      }
      if(payload.center){
        const p=displayCoordinate(payload.center);
        L.circleMarker([p[1],p[0]],{radius:7,color:'#fff',weight:2,fillColor:'#d27438',fillOpacity:1}).addTo(layers);
      }
      const bounds=layers.getBounds();
      if(bounds.isValid())map.fitBounds(bounds,{padding:[24,24],maxZoom:16});
      else map.setView([0,0],2);
      const tiles=L.tileLayer(payload.config.tile_url,{
        maxZoom:19,attribution:payload.config.tile_attribution,
        referrerPolicy:'strict-origin-when-cross-origin',updateWhenIdle:true,keepBuffer:1
      });
      tiles.on('tileerror',()=>fail('底图瓦片加载失败'));
      tiles.on('load',()=>{
        if(failed)return;clearTimeout(timer);
        setFallback(false);status.textContent=roadMap?'浅色底图 · '+coordinateNote:'Leaflet 在线底图已加载；'+coordinateNote;
      });
      timer=setTimeout(()=>fail('底图瓦片加载超时'),15000);
      status.textContent='Leaflet 已加载，正在读取底图瓦片；下方离线边界始终可用。';
      tiles.addTo(map);
    }catch(_){fail('Leaflet 地图初始化失败');}
  }
  const css=document.createElement('link');css.rel='stylesheet';
  css.href='@@LEAFLET_CSS@@';css.integrity='@@LEAFLET_CSS_INTEGRITY@@';css.crossOrigin='anonymous';
  css.onload=()=>{cssReady=true;initialize();};css.onerror=()=>fail('Leaflet 样式加载失败');
  const sdk=document.createElement('script');sdk.src='@@LEAFLET_JS@@';
  sdk.integrity='@@LEAFLET_JS_INTEGRITY@@';sdk.crossOrigin='anonymous';
  sdk.onload=()=>{scriptReady=true;initialize();};sdk.onerror=()=>fail('Leaflet 地图库加载失败');
  timer=setTimeout(()=>fail('Leaflet 地图库加载超时'),15000);
  document.head.appendChild(css);document.head.appendChild(sdk);
})();"""

_JSAPI = r"""
  window._AMapSecurityConfig=payload.config.security_js_code
    ?{securityJsCode:payload.config.security_js_code}
    :{serviceHost:payload.config.security_proxy};
  const sdk=document.createElement('script');
  sdk.src='https://webapi.amap.com/maps?v=2.0&key='+encodeURIComponent(payload.config.js_api_key);
  sdk.onerror=()=>fail('高德地图库加载失败');
  sdk.onload=()=>{
    if(failed)return;
    if(!window.AMap){fail('高德地图库不可用');return;}
    try{
      container.classList.remove('hidden');
      map=new AMap.Map('online-map',{zoom:12,viewMode:'2D',...(roadMap?{mapStyle:'amap://styles/whitesmoke'}:{}),center:payload.center?displayCoordinate(payload.center):undefined});
      map.on('error',()=>fail('高德底图加载失败'));
      map.on('complete',()=>{
        if(failed)return;clearTimeout(timer);
        setFallback(false);status.textContent=roadMap?'浅色底图 · '+coordinateNote:'在线高德地图已加载；'+coordinateNote;
      });
      const overlays=[],cells=[];
      function pointMarker(position,center=false,color=null){
        const content=document.createElement('span');
        content.className='qianyu-map-point';
        content.textContent='●';
        content.setAttribute('aria-label',center?'分析中心点':'分析结果点');
        Object.assign(content.style,{display:'block',fontSize:center?'24px':'19px',lineHeight:'1',
          color:center?'#c34d19':(color||'#1677ff'),textShadow:'-1px 0 white, 0 1px white, 1px 0 white, 0 -1px white'});
        return new AMap.Marker({position,content,anchor:'center'});
      }
      function converted(value){
        return typeof value[0]==='number'?displayCoordinate(value):value.map(converted);
      }
      function add(geometry,properties){
        const {color,label,detail}=properties;
        const kind=geometry.type;
        if(kind==='GeometryCollection'){geometry.geometries.forEach(item=>add(item,properties));return;}
        if(kind==='MultiPolygon'){geometry.coordinates.forEach(polygon=>add({type:'Polygon',coordinates:polygon},properties));return;}
        if(kind==='MultiLineString'){geometry.coordinates.forEach(line=>add({type:'LineString',coordinates:line},properties));return;}
        if(kind==='MultiPoint'){geometry.coordinates.forEach(point=>add({type:'Point',coordinates:point},properties));return;}
        const coordinates=converted(geometry.coordinates);let overlay;
        if(kind==='Polygon')overlay=new AMap.Polygon({path:coordinates,strokeColor:color||'#1677ff',strokeWeight:2,fillColor:color||'#1677ff',fillOpacity:color ? .65 : .2});
        else if(kind==='LineString')overlay=new AMap.Polyline({path:coordinates,strokeColor:color||'#1677ff',strokeWeight:properties.weight||3,zIndex:properties.weight?50+properties.weight:50,strokeOpacity:roadMap ? .90 : 1,strokeStyle:'solid',lineJoin:'round',lineCap:'round'});
        else if(kind==='Point')overlay=pointMarker(coordinates,false,color);
        if(overlay){
          map.add(overlay);overlays.push(overlay);
          cells.push([overlay,kind,properties]);
          if((label||detail)&&typeof overlay.on==='function')overlay.on('click',event=>{
            const node=document.createElement('div');node.textContent=[properties.label,properties.detail].filter(Boolean).join(' · ');
            new AMap.InfoWindow({content:node}).open(map,event.lnglat);
          });
        }
      }
      payload.geometry.features.forEach(feature=>add(feature.geometry,feature.properties));
      if(payload.metrics){
        const apply=values=>cells.forEach(([overlay,kind,props],i)=>{
          Object.assign(props,values[i]);
          if(kind==='Point'){const content=overlay.getContent?.();if(content?.style)content.style.color=props.color;}
          else overlay.setOptions({strokeColor:props.color,fillColor:props.color});
        });
        document.addEventListener('qianyu-map-metric',event=>apply(event.detail));
        if(window.qianyuMetricValues)apply(window.qianyuMetricValues);
      }
      if(payload.center){const marker=pointMarker(displayCoordinate(payload.center),true);map.add(marker);overlays.push(marker);}
      if(overlays.length){
        if(roadMap)map.setFitView(overlays,true,[30,30,32,32],16);
        else map.setFitView(overlays);
      }
    }catch(_){fail('高德地图初始化失败');}
  };
  timer=setTimeout(()=>fail('高德底图加载超时'),15000);
  document.head.appendChild(sdk);
})();"""


def is_direct_jsapi(map_config, map_mode="auto"):
    """Whether a report will embed the browser security code."""
    from .config import actual_map_mode, jsapi_auth_mode
    settings = dict(map_config or {})
    if map_mode != "auto":
        settings["mode"] = map_mode
    return actual_map_mode(settings) == "jsapi" and jsapi_auth_mode(settings) == "direct"


def prepare_map(map_config, map_mode="auto", coordinate_system="GCJ-02"):
    """Return the browser payload and CSP for the selected renderer."""
    from .config import MAP_AWAITING_CHOICE, actual_map_mode, resolve_map_config
    if not isinstance(map_config, (dict, type(None))):
        raise ValueError("地图配置必须为对象")
    settings = dict(map_config or {})
    requested = settings.get("mode", "auto") if map_mode == "auto" else map_mode
    try:
        settings = resolve_map_config(settings, map_mode=requested)
    except SkillError as exc:
        raise ValueError(exc.message) from None
    mode = actual_map_mode(settings)
    if mode == MAP_AWAITING_CHOICE:
        raise ValueError("待选择底图：先配置 JSAPI 或明确选择 leaflet/offline")
    source = re.sub(r"[^a-z0-9]", "", str(coordinate_system).lower())
    if mode != "offline" and source not in ("wgs84", "gcj02"):
        raise ValueError("在线地图仅支持 GCJ-02 或 WGS-84 结果坐标，请使用 offline 展示其他坐标系")
    public, provider, notice = None, "", ""
    if mode == "leaflet":
        host = urlsplit(settings["tile_url"]).hostname or ""
        osm = host == "tile.openstreetmap.org" or host.endswith(".tile.openstreetmap.org")
        public = {name: settings[name] for name in ("tile_url", "tile_coordinate_system")}
        public.update(mode=mode, coordinateSystem=settings["tile_coordinate_system"],
                      tile_attribution=html.escape(settings["tile_attribution"], quote=True), requiresReferer=osm)
        script = _COMMON + _COORDINATES + _LEAFLET
        for name in ("LEAFLET_JS", "LEAFLET_CSS", "LEAFLET_JS_INTEGRITY", "LEAFLET_CSS_INTEGRITY"):
            script = script.replace("@@"+name+"@@", globals()[name])
        tile = urlsplit(settings["tile_url"])
        origin = tile.scheme + "://" + tile.netloc
        extra = {"script": LEAFLET_JS, "style": LEAFLET_CSS, "img": "data: " + origin,
                 "connect": "'none'", "worker": "'none'"}
        status = "Leaflet 在线底图加载中；离线边界始终可用。"
        if osm:
            provider = ('<p class="small muted"><a href="https://www.openstreetmap.org/copyright" '
                        'target="_blank" rel="noopener noreferrer">© OpenStreetMap contributors · ODbL</a></p>')
    elif mode == "jsapi":
        public = {"js_api_key": settings["js_api_key"], "mode": mode, "coordinateSystem": "gcj02"}
        upstreams = "https://*.amap.com https://*.autonavi.com"
        if is_direct_jsapi(settings):
            public["security_js_code"] = settings["security_js_code"]
            notice = DIRECT_JSAPI_NOTICE
        else:
            public["security_proxy"] = settings["security_proxy"]
            proxy = urlsplit(settings["security_proxy"])
            upstreams += " " + proxy.scheme + "://" + proxy.netloc
        script = _COMMON + _COORDINATES + _JSAPI
        # The JSAPI renderer needs runtime compilation, including in its blob worker.
        extra = {"script": "'unsafe-eval' https://webapi.amap.com https://*.amap.com", "style": "https://*.amap.com",
                 "img": "data: blob: " + upstreams, "connect": upstreams, "worker": "blob:"}
        status = "在线高德地图加载中；离线边界始终可用。"
    else:
        script = ""
        extra = {"script": "", "style": "", "img": "data:", "connect": "'none'", "worker": "'none'"}
        status = "已选择离线展示，当前为无底图边界示意。"
    inline = "'sha256-" + base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() + "'" if script else "'none'"
    csp = ("default-src 'none'; script-src " + inline + (" " + extra["script"] if extra["script"] else "")
           + "; style-src 'unsafe-inline'" + (" " + extra["style"] if extra["style"] else "")
           + "; img-src " + extra["img"] + "; connect-src " + extra["connect"]
           + "; worker-src " + extra["worker"] + "; object-src 'none'; base-uri 'none'; form-action 'none'")
    # The standalone direct JSAPI page is for local use; the SDK loads its own
    # runtime and assets. Other modes keep their scoped resource policies.
    if notice == DIRECT_JSAPI_NOTICE:
        csp = ""
    return {"config": public, "coordinateSystem": source, "mode": mode, "script": script,
            "csp": csp, "status": status, "provider": provider, "notice": notice}
