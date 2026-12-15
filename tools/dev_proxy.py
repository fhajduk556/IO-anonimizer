"""Pośrednik HTTP -> HTTPS tylko do testów interfejsu w przeglądarkach, które odrzucają certyfikat samopodpisany.

python tools/dev_proxy.py  ->  http://127.0.0.1:8090
"""
import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

UPSTREAM = "https://localhost:8443"
client = httpx.AsyncClient(base_url=UPSTREAM, verify=False, timeout=300)
HOP = {"host", "content-length", "transfer-encoding", "connection", "content-encoding"}


async def proxy(req: Request) -> Response:
    headers = {k: v for k, v in req.headers.items() if k.lower() not in HOP}
    r = await client.request(req.method, req.url.path, params=req.query_params,
                             content=await req.body(), headers=headers)
    out = Response(r.content, status_code=r.status_code)
    for k, v in r.headers.multi_items():
        if k.lower() not in HOP:
            out.headers.append(k, v)
    return out


app = Starlette(routes=[Route("/{p:path}", proxy, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])])

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8090, log_level="warning")
