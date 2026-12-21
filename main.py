import os
import re

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from fastapi.responses import JSONResponse

from shared import agents, chat, modules, runner
from shared.settings import settings
from shared.tools.bash_runner import answer_sudo, chat_dir, request_stop, valid_sid
from preview_api import router as preview_router

modules.load_all()          # registers the tools of every module (business/, ...)

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(preview_router)
modules.mount(app)          # routers declared by modules (e.g. the Facebook webhook)

PUBLIC_PATHS = modules.public_paths()
_TUNNEL_HEADERS = ("cf-connecting-ip", "cf-ray", "cf-visitor")


@app.middleware("http")
async def tunnel_guard(request: Request, call_next):
    """A request that came through a Cloudflare tunnel may only reach the paths modules declare public
    (the webhook). The UI and the agent API stay local. Set ALLOW_PUBLIC_UI=1 to switch this off."""
    if (os.getenv("ALLOW_PUBLIC_UI") != "1" and any(h in request.headers for h in _TUNNEL_HEADERS)
            and request.url.path not in PUBLIC_PATHS):
        return JSONResponse({"detail": "not available from the internet"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def no_cache_static(request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/static/") or request.url.path == "/":
        resp.headers["Cache-Control"] = "no-store"
    return resp


app.mount("/static", StaticFiles(directory="static"), name="static")


class ChatReq(BaseModel):
    session: str
    text: str
    agent: str | None = None


class StopReq(BaseModel):
    session: str


class SudoReq(BaseModel):
    session: str
    id: str
    allow: bool
    password: str = ""
    remember: bool = False


@app.get("/")
def index():
    return FileResponse("static/index.html")


@app.get("/api/agents")
def list_agents():
    return agents.public()


@app.get("/api/sessions")
def sessions():
    return chat.list_sessions()


@app.post("/api/session")
def new_session(agent: str | None = None):
    s = chat.new_session(agent)
    return {"id": s["id"], "title": s["title"], "agent": s["agent"]}


@app.get("/api/session/{sid}")
def session(sid: str):
    v = chat.view(sid)
    if v is None:
        raise HTTPException(404, "unknown session")
    return v


@app.delete("/api/session/{sid}")
def delete_session(sid: str):
    if not valid_sid(sid):
        raise HTTPException(400, "bad session id")
    if chat.is_busy(sid):
        raise HTTPException(409, "this chat is still running; stop it first")
    if not chat.delete_session(sid):
        raise HTTPException(404, "unknown session")
    runner.forget(sid)
    return {"ok": True}


@app.post("/api/chat")
def chat_turn(req: ChatReq):
    if req.agent and req.agent not in agents.AGENTS:
        raise HTTPException(400, f"unknown agent '{req.agent}'")
    if runner.start(req.session, req.text, req.agent) is None:
        raise HTTPException(409, "the previous turn is still running in this chat")
    return {"ok": True}


@app.get("/api/events")
def events(session: str, after: int = 0):
    if not valid_sid(session):
        raise HTTPException(400, "bad session id")
    return runner.poll(session, max(0, after))


@app.post("/api/sudo")
def sudo(req: SudoReq):
    ok = answer_sudo(req.session, req.id, req.allow, req.password, req.remember)
    return {"ok": ok}


@app.post("/api/stop")
def stop(req: StopReq):
    return {"status": "ok", "killed_process": request_stop(req.session)}


def _visible(p, root) -> bool:
    return p.is_file() and not any(part.startswith(".") for part in p.relative_to(root).parts)


@app.get("/api/files")
def files(session: str = ""):
    if not valid_sid(session):
        return {"tree": "Workspace is empty"}
    root = chat_dir(session)
    items = [f"{p.relative_to(root)}  ({p.stat().st_size}B)" for p in sorted(root.rglob("*")) if _visible(p, root)]
    return {"tree": "\n".join(items) if items else "Workspace is empty"}


@app.get("/api/raw")
def raw(session: str, path: str):
    if not valid_sid(session):
        return {"error": "Not found"}
    root = chat_dir(session).resolve()
    p = (root / path).resolve()
    if root not in p.parents or not p.is_file():
        return {"error": "Not found"}
    return {"path": path, "content": p.read_text(encoding="utf-8", errors="replace")}


@app.delete("/api/file")
def delete_file(session: str, path: str):
    if not valid_sid(session):
        raise HTTPException(400, "bad session id")
    root = chat_dir(session).resolve()
    p = (root / path).resolve()
    if root not in p.parents or not _visible(p, root):
        raise HTTPException(404, "file not found")
    p.unlink()
    parent = p.parent
    while parent != root and not any(parent.iterdir()):
        parent.rmdir()
        parent = parent.parent
    return {"ok": True}


@app.post("/api/upload")
async def upload(request: Request, session: str, name: str):
    if not valid_sid(session):
        raise HTTPException(400, "bad session id")
    base = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", os.path.basename(name)).strip(". ") or "upload"
    data = await request.body()
    if len(data) > settings.max_upload:
        raise HTTPException(413, "file too large (max 50 MB)")
    root = chat_dir(session)
    stem, ext = os.path.splitext(base)
    dest, i = root / base, 0
    while dest.exists():
        i += 1
        dest = root / f"{stem}-{i}{ext}"
    dest.write_bytes(data)
    return {"path": dest.name, "size": len(data)}


if __name__ == "__main__":
    import socket
    import uvicorn
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 80)); lan = s.getsockname()[0]; s.close()
    except Exception:
        lan = "<your-LAN-IP>"
    print(f"\n  Local:   http://localhost:{settings.port}\n  Network: http://{lan}:{settings.port}\n")
    uvicorn.run(app, host=settings.host, port=settings.port)
