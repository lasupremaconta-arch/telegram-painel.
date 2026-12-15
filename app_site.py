"""Telegram Auto-Mensagens: painel web + Telethon.
Rodar:  pip install -r requirements.txt && python app.py  ->  http://127.0.0.1:8080
"""
import asyncio, json, os, random, secrets, threading, time
from functools import wraps
from flask import Flask, Response, jsonify, request, session
from telethon import TelegramClient, events, utils
from telethon.errors import SessionPasswordNeededError
from telethon.tl.types import PeerChannel, UpdateChannel, UpdateChatDefaultBannedRights

CFG_FILE, COOLDOWN = "config.json", 30  # segundos entre envios iguais no mesmo grupo
PANEL_PW = os.environ.get("PANEL_PASSWORD") or secrets.token_urlsafe(8)

loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()
run = lambda coro: asyncio.run_coroutine_threadsafe(coro, loop).result(90)

try: cfg = json.load(open(CFG_FILE))
except Exception: cfg = {"api_id": "", "api_hash": "", "rules": {}}
save = lambda: json.dump(cfg, open(CFG_FILE, "w"), indent=1, ensure_ascii=False)

client, logged, pending, poll_on = None, False, {}, False
closed_state, last_sent = {}, {}

def rule(cid):
    r = cfg["rules"].get(str(cid))
    return r if r and r.get("enabled") else None

async def say(cid, text, delay, reply_to, kind):
    if not text or time.time() - last_sent.get((cid, kind), 0) < COOLDOWN: return
    last_sent[(cid, kind)] = time.time()
    await asyncio.sleep(delay + random.uniform(0, 2))
    await client.send_message(cid, text, reply_to=reply_to)

def transition(cid, closed):
    was, closed_state[cid] = closed_state.get(cid), closed
    r = rule(cid)
    if was is True and not closed and r and r.get("open_text"):  # fechado -> aberto
        asyncio.create_task(say(cid, r["open_text"], r.get("open_delay", 3), None, "open"))

async def check_open(cid):
    if not rule(cid): return
    rights = getattr(await client.get_entity(cid), "default_banned_rights", None)
    transition(cid, bool(rights and rights.send_messages))

async def is_admin(e):
    if e.sender_id is None or e.sender_id == e.chat_id: return True  # admin anônimo
    try: return bool((await client.get_permissions(e.chat_id, e.sender_id)).is_admin)
    except Exception: return False

async def on_msg(e):
    r = rule(e.chat_id)
    if r and r.get("admin_text") and await is_admin(e):
        asyncio.create_task(say(e.chat_id, r["admin_text"], r.get("admin_delay", 5),
                                e.id if r.get("reply") else None, "admin"))

async def on_raw(u):
    try:
        if isinstance(u, UpdateChannel):
            await check_open(utils.get_peer_id(PeerChannel(u.channel_id)))
        elif isinstance(u, UpdateChatDefaultBannedRights):
            transition(utils.get_peer_id(u.peer), bool(u.default_banned_rights.send_messages))
    except Exception as ex: print("raw:", ex)

async def poller():  # rede de segurança caso algum update não chegue
    while True:
        await asyncio.sleep(8)
        for cid in list(cfg["rules"]):
            try: await check_open(int(cid))
            except Exception as ex: print("poll:", ex)

def setup():
    global logged, poll_on
    client.add_event_handler(on_msg, events.NewMessage(incoming=True))
    client.add_event_handler(on_raw, events.Raw())
    logged = True
    if not poll_on: poll_on = True; loop.create_task(poller())

async def boot():
    global client
    client = TelegramClient("session", int(cfg["api_id"]), cfg["api_hash"])
    await client.connect()
    if await client.is_user_authorized(): setup(); return True
    return False

app = Flask(__name__); app.secret_key = secrets.token_hex(16)

def auth(f):
    @wraps(f)
    def w(*a, **k):
        return f(*a, **k) if session.get("ok") else (jsonify(ok=False, error="Faça login no painel"), 401)
    return w

@app.errorhandler(Exception)
def err(e): return jsonify(ok=False, error=str(e)), 400

@app.get("/")
def index(): return Response(PAGE, mimetype="text/html")

@app.get("/api/status")
def status():
    return jsonify(panel=bool(session.get("ok")), tg="ready" if logged else "code" if pending else "none")

@app.post("/api/panel")
def panel():
    session["ok"] = secrets.compare_digest(request.json.get("password", ""), PANEL_PW)
    return jsonify(ok=session["ok"], error=None if session["ok"] else "Senha incorreta")

@app.post("/api/send")
@auth
def send():
    d = request.json
    cfg.update(api_id=d["api_id"].strip(), api_hash=d["api_hash"].strip()); save()
    async def go():
        if client: await client.disconnect()
        if await boot(): return "ready"
        r = await client.send_code_request(d["phone"].strip())
        pending.update(phone=d["phone"].strip(), hash=r.phone_code_hash)
        return "code"
    return jsonify(ok=True, step=run(go()))

@app.post("/api/verify")
@auth
def verify():
    d = request.json
    async def go():
        try: await client.sign_in(pending["phone"], d["code"].strip(), phone_code_hash=pending["hash"])
        except SessionPasswordNeededError:
            if not d.get("password"): return "password"
            await client.sign_in(password=d["password"])
        setup(); return "ready"
    step = run(go())
    if step == "ready": pending.clear()
    return jsonify(ok=True, step=step)

@app.get("/api/groups")
@auth
def groups():
    async def go():
        return [{"id": x.id, "title": x.title} async for x in client.iter_dialogs() if x.is_group]
    return jsonify(ok=True, groups=run(go()), rules=cfg["rules"])

@app.post("/api/rules")
@auth
def rules():
    cfg["rules"] = request.json["rules"]; save()
    closed_state.clear()
    return jsonify(ok=True)

PAGE = r"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Auto-mensagens Telegram</title>
<style>
:root{color-scheme:dark;--bg:#0b1020;--card:#141c31;--card2:#10182a;--tx:#edf2ff;--mut:#a3afc8;--ln:#283653;--ac:#6d8cff;--ac2:#8b5cf6;--ok:#39c98a;--shadow:0 18px 45px #0004}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 15% 0%,#253568 0,transparent 42%),radial-gradient(ellipse at 100% 20%,#35235d 0,transparent 35%),var(--bg);color:var(--tx);font:15px/1.55 system-ui,-apple-system,Segoe UI,sans-serif}
main{width:min(760px,100%);margin:0 auto;padding:34px 18px 70px}
h1{font-size:clamp(1.65rem,5vw,2.2rem);letter-spacing:-.04em;margin:0 0 6px;font-weight:800}
h1:before{content:"✦";color:#9aaeff;margin-right:10px}
h2{font-size:1.05rem;margin:0 0 12px;letter-spacing:-.01em}
p{color:var(--mut);margin:6px 0 14px}
#app{margin-top:22px}
.card{background:linear-gradient(145deg,#19243d,#121a2d);border:1px solid var(--ln);border-radius:18px;padding:20px;margin:14px 0;box-shadow:var(--shadow)}
label{display:block;font-size:.88rem;color:#bdc8df;margin:13px 0 0;font-weight:600}
input:not([type=checkbox]),textarea{display:block;width:100%;margin-top:6px;padding:12px 13px;font:inherit;color:var(--tx);background:#0b1325;border:1px solid #344361;border-radius:11px;outline:none;transition:border-color .15s,box-shadow .15s}
input:not([type=checkbox]):focus,textarea:focus{border-color:var(--ac);box-shadow:0 0 0 3px #6d8cff26}
textarea{min-height:92px;resize:vertical}
input[type=checkbox]{width:18px;height:18px;accent-color:var(--ac);margin:0 8px 0 0}
.row{display:flex;align-items:center;gap:4px;color:var(--tx);font-weight:650;margin-top:14px}
button{display:block;width:100%;margin-top:19px;padding:13px 16px;font:inherit;font-weight:750;color:white;background:linear-gradient(100deg,var(--ac),var(--ac2));border:0;border-radius:12px;cursor:pointer;box-shadow:0 8px 22px #536de044;transition:transform .15s,filter .15s}
button:hover{filter:brightness(1.1);transform:translateY(-1px)}button:active{transform:translateY(0)}
#app:empty:after{content:""}
@media(min-width:600px){main{padding-top:48px}.card{padding:24px}}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style></head><body><main><h1>Auto-mensagens Telegram</h1><div id="app">Carregando…</div></main>
<script>
const app=document.getElementById('app'),v=id=>document.getElementById(id).value;
const esc=s=>(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const api=async(p,b)=>{const r=await fetch('/api/'+p,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{});const j=await r.json();if(j.ok===false)alert(j.error);return j};
const f=(id,l,t='text',ph='')=>`<label>${l}<input id="${id}" type="${t}" placeholder="${ph}"></label>`;
async function render(){
 const s=await api('status');
 if(!s.panel)return app.innerHTML=`<div class="card"><h2>Entrar no painel</h2>${f('pw','Senha do painel','password')}<button onclick="doPanel()">Entrar</button></div>`;
 if(s.tg=='none')return app.innerHTML=`<div class="card"><h2>Conectar sua conta</h2><p>Pegue o API ID e o API Hash em my.telegram.org.</p>${f('aid','API ID')}${f('ah','API Hash')}${f('ph','Telefone com DDI','tel','+5511999999999')}<button onclick="doSend()">Enviar código</button></div>`;
 if(s.tg=='code')return app.innerHTML=`<div class="card"><h2>Confirmar código</h2>${f('cd','Código recebido no Telegram')}${f('pa','Senha de 2 etapas (se tiver)','password')}<button onclick="doVerify()">Conectar</button></div>`;
 groups();
}
async function doPanel(){const r=await api('panel',{password:v('pw')});if(r.ok)render()}
async function doSend(){const r=await api('send',{api_id:v('aid'),api_hash:v('ah'),phone:v('ph')});if(r.ok)render()}
async function doVerify(){const r=await api('verify',{code:v('cd'),password:v('pa')});if(r.step=='password')alert('Informe a senha de 2 etapas.');else if(r.ok)render()}
async function groups(){
 app.innerHTML='Carregando grupos…';
 const g=await api('groups');if(!g.groups)return;
 app.innerHTML=g.groups.map(x=>{const r=g.rules[x.id]||{};return `<div class="card" data-id="${x.id}"><h2>${esc(x.title)}</h2>
 <label class="row"><input type="checkbox" class="en" ${r.enabled?'checked':''}> Ativar neste grupo</label>
 <label>Mensagem quando o grupo for aberto<textarea class="ot">${esc(r.open_text)}</textarea></label>
 <label>Esperar (segundos)<input type="number" class="od" value="${r.open_delay??3}"></label>
 <label>Mensagem depois que um admin escrever<textarea class="at">${esc(r.admin_text)}</textarea></label>
 <label>Esperar (segundos)<input type="number" class="ad" value="${r.admin_delay??5}"></label>
 <label class="row"><input type="checkbox" class="rp" ${r.reply?'checked':''}> Responder à mensagem do admin</label></div>`}).join('')+'<button onclick="save()">Salvar regras</button>';
}
async function save(){
 const rules={};
 document.querySelectorAll('.card[data-id]').forEach(c=>{const q=s=>c.querySelector(s);
  const r={enabled:q('.en').checked,open_text:q('.ot').value,open_delay:+q('.od').value,admin_text:q('.at').value,admin_delay:+q('.ad').value,reply:q('.rp').checked};
  if(r.enabled||r.open_text||r.admin_text)rules[c.dataset.id]=r});
 if((await api('rules',{rules})).ok)alert('Regras salvas');
}
render();
</script></body></html>"""

if __name__ == "__main__":
    if cfg.get("api_id") and os.path.exists("session.session"): run(boot())
    print(f"\nPainel: http://127.0.0.1:{os.environ.get('PORT', 8080)}   senha: {PANEL_PW}\n")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8080)))
