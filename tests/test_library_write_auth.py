"""Visitors can read, import and simulate; only the operator changes server data."""
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import observability
from app.main import app
from app.storage import models as storage

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "t" * 40
AUTH = {"Authorization": "Bearer " + TOKEN}
DRAFT = {"name": "Growth", "stocks": [{"id": "s", "name": "S", "initial_value": 1}],
         "flows": [{"id": "f", "name": "F", "equation": "S*0.1", "target": "s"}],
         "time_settings": {"start": 0, "end": 2, "dt": 1}}
XMILE = ('<xmile version="1.0" xmlns="http://docs.oasis-open.org/xmile/ns/XMILE/v1.0"><header><name>X</name></header>'
         '<sim_specs><start>0</start><stop>2</stop><dt>1</dt></sim_specs><model><variables>'
         '<stock name="S"><eqn>1</eqn></stock></variables></model></xmile>')
MDL = "S=INTEG(1,0) ~ units ~ note |\\nINITIAL TIME=0 ~ ~ |\\nFINAL TIME=2 ~ ~ |\\nTIME STEP=1 ~ ~ |".replace("\\n", chr(10))


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "models").mkdir()
    monkeypatch.setattr(storage, "MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(observability, "CUSTOM_INSTRUCTIONS_FILE", str(tmp_path / "custom.json"))
    monkeypatch.setenv("SYSTEMS_MODELER_WRITE_TOKEN", TOKEN)
    return TestClient(app)


def stored(tmp_path):
    return {str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def writes(identifier):
    rows = [("POST", "/api/models", {"json": DRAFT}), ("PUT", "/api/models/" + identifier, {"json": {"name": "Changed"}}),
            ("DELETE", "/api/models/" + identifier, {}), ("POST", "/llm/custom", {"json": {"generation": "Changed"}})]
    if any(getattr(route, "path", "") == "/api/models/{model_id}/data-links" for route in app.routes):
        rows.append(("POST", f"/api/models/{identifier}/data-links", {"files": [("files", ("k.csv", b"k,1"))]}))
    return rows


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer ", "Bearer wrong", "Basic " + TOKEN, TOKEN, "Bearer \u00e9"])
def test_writes_without_the_token_change_nothing(client, tmp_path, header):
    identifier = client.post("/api/models", json=DRAFT, headers=AUTH).json()["id"]
    before = stored(tmp_path)
    headers = {} if header is None else {"Authorization": header.encode("latin-1")}
    for method, url, body in writes(identifier):
        response = client.request(method, url, headers=headers, **body)
        assert response.status_code == 401, (method, url, response.text)
        assert response.headers["www-authenticate"] == "Bearer"
    assert stored(tmp_path) == before


@pytest.mark.parametrize("value", [None, "", "short"])
def test_a_missing_or_short_configured_token_refuses_every_write(client, tmp_path, monkeypatch, value):
    identifier = client.post("/api/models", json=DRAFT, headers=AUTH).json()["id"]
    before = stored(tmp_path)
    if value is None:
        monkeypatch.delenv("SYSTEMS_MODELER_WRITE_TOKEN")
    else:
        monkeypatch.setenv("SYSTEMS_MODELER_WRITE_TOKEN", value)
    for method, url, body in writes(identifier):
        assert client.request(method, url, headers={"Authorization": "Bearer " + (value or "")}, **body).status_code == 403
    assert stored(tmp_path) == before


def test_the_operator_can_create_update_and_delete(client):
    identifier = client.post("/api/models", json=DRAFT, headers=AUTH).json()["id"]
    assert client.put("/api/models/" + identifier, json={"name": "Changed"}, headers=AUTH).json()["name"] == "Changed"
    assert client.get("/api/models/" + identifier).json()["name"] == "Changed"
    assert client.delete("/api/models/" + identifier, headers=AUTH).status_code == 200
    assert client.get("/api/models/" + identifier).status_code == 404
    assert client.post("/llm/custom", json={"generation": "x"}, headers=AUTH).status_code == 200


def test_visitors_import_simulate_and_export_with_nothing_stored(client, tmp_path):
    before = stored(tmp_path)
    imports = [client.post("/api/models/import/json", json=DRAFT),
               client.post("/api/models/import/xmile", files={"file": ("m.xmile", XMILE)}),
               client.post("/api/models/import/mdl", files={"file": ("m.mdl", MDL)})]
    assert [r.status_code for r in imports] == [200] * 3, [r.text for r in imports]
    assert len({r.json()["id"] for r in imports}) == 3
    assert imports[0].json()["connectors"]
    for response in imports:
        run = client.post("/api/simulate", json={"model": response.json()})
        assert run.status_code == 200, run.text
        assert client.get("/api/models/" + response.json()["id"]).status_code == 404
    assert client.post("/api/models/export/xmile", json=imports[0].json()).status_code == 200
    assert stored(tmp_path) == before


def test_every_model_route_that_changes_data_is_listed():
    """A new POST, PUT, PATCH or DELETE under /api/models needs a decision here."""
    drafts = {"/api/models/import/json", "/api/models/import/xmile", "/api/models/import/mdl",
              "/api/models/export/xmile", "/api/models/data-links"}
    from app.write_guard import require_operator
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/models") or not route.methods - {"GET", "HEAD", "OPTIONS"}:
            continue
        guarded = any(d.call is require_operator for d in route.dependant.dependencies)
        assert guarded != (path in drafts), path


def test_browser_save_keeps_every_field_and_reports_a_full_store():
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        pytest.skip("Node needed for the browser store")
    script = """
const vm=require('node:vm'),assert=require('node:assert/strict');
const store=new Map();let full=false;
global.document={addEventListener(){},getElementById(){return null;}};
global.localStorage={getItem:k=>store.get(k)??null,setItem:(k,v)=>{if(full)throw new Error('QuotaExceededError');store.set(k,v);}};
const users=vm.runInThisContext(SOURCE+';UserModels');
const model={id:null,name:'M',stocks:[{id:'s'}],dimensions:[{name:'D'}],modules:[{id:'m'}],module_definitions:{a:{}},
 macros:[{name:'x'}],source_document:{text:'t'},data_links:[{id:'d'}]};
const saved=users.save(model);
assert(saved.id.startsWith('user-'));
for(const key of ['stocks','dimensions','modules','module_definitions','macros','source_document','data_links'])
 assert.deepEqual(users.get(saved.id)[key],model[key]);
full=true;assert.throws(()=>users.save(model),/no room/);assert.equal(users.getAll().length,1);
"""
    import json
    source = "const SOURCE=" + json.dumps((ROOT / "static/js/user-models.js").read_text()) + ";" + script
    result = subprocess.run([node], input=source, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


def run_node(script, **sources):
    import json
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        pytest.skip("Node needed for the browser files")
    head = "".join(f"const {name}={json.dumps((ROOT / path).read_text())};" for name, path in sources.items())
    result = subprocess.run([node], input=head + script, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_an_older_browser_copy_opens_only_when_the_server_copy_is_gone():
    run_node("""
const vm=require('node:vm'),assert=require('node:assert/strict');
global.document={getElementById:()=>({value:''})};global.window={location:{search:''},addEventListener(){}};
global.Canvas={render(){},fitToModel(){}};global.Simulation={clear(){}};
const old={id:'11111111-2222-3333-4444-555555555555',name:'Old copy'};let status=503;const toasts=[];
global.UserModels={get:id=>id===old.id?old:undefined};
global.fetch=async()=>({ok:status===200,status,json:async()=>({id:old.id,name:'Server copy',modules:[{id:'m'}]}),headers:new Headers()});
const app=vm.runInThisContext(APP+';App');
for(const n of ['generateMissingConnectors','updatePropertiesPanel','syncStepCount'])app[n]=()=>{};
app.showToast=m=>toasts.push(m);app.model={name:'Before'};console.error=()=>{};
(async()=>{
 for(status of [500,502,503]){await app.loadModel(old.id);assert.equal(app.model.name,'Before');assert.match(toasts.at(-1),/did not answer/);}
 status=200;await app.loadModel(old.id);assert.equal(app.model.name,'Server copy');
 status=404;await app.loadModel(old.id);assert.equal(app.model.name,'Old copy');assert.match(toasts.at(-1),/older copy/);
})().catch(e=>{console.log(e);process.exitCode=1;});
""", APP="static/js/app.js")


def test_an_import_that_could_not_be_saved_says_so_along_with_its_notes():
    run_node("""
const vm=require('node:vm'),assert=require('node:assert/strict');
const handlers={},indicator={style:{},classList:{add(){},remove(){}}},toasts=[];
global.document={getElementById:id=>id==='mode-indicator'?indicator:{addEventListener:(k,f)=>{handlers[id+':'+k]=f;}}};
global.setTimeout=()=>0;global.FormData=class{append(){}};
global.App={loadModelData(){},showToast:(m,k)=>toasts.push([m,k])};
global.UserModels={save(){throw new Error('no room');},populateDropdown(){}};
global.fetch=async()=>({ok:true,json:async()=>({id:'m',source_document:{diagnostics:[{message:'A note.'}]}})});
vm.runInThisContext(IMPORT);
(async()=>{
 await handlers['xmile-file-input:change']({target:{files:[{name:'a.mdl'}],value:''}});
 assert.equal(toasts.length,1);assert.equal(toasts[0][1],'error');
 assert.match(toasts[0][0],/not saved: no room.*A note\\./);assert.match(indicator.textContent,/not saved/);
})().catch(e=>{console.log(e);process.exitCode=1;});
""", IMPORT="static/js/xmile-import.js")
