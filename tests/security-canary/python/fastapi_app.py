import subprocess, requests, sqlite3
from sqlalchemy import text
from fastapi import FastAPI
api = FastAPI()
@api.get("/cmd")
def cmd(h: str):
    return subprocess.run("ping -c1 " + h, shell=True)  # V:CMDI
@api.get("/sql")
def sql(n: str):
    return sqlite3.connect("x").execute(f"SELECT * FROM t WHERE n='{n}'").fetchall()  # V:SQLI
@api.get("/path")
def path(f: str):
    return open("/data/" + f).read()  # V:PATH
@api.get("/ssrf")
def ssrf(u: str):
    return requests.get(u).text  # V:SSRF
@api.get("/eval")
def ev(e: str):
    return eval(e)  # V:EVAL
@api.get("/sqlvar")
def sqlvar(n: str, session):
    q = "SELECT * FROM t WHERE n='" + n + "'"
    return session.execute(q)  # V:SQLIVAR
@api.get("/pipeline")
def pipeline_run(run_id: str):
    return pipeline.execute(run_id, 1)  # not a database: no finding
@api.get("/param")
def param(item_id: str, session):
    return session.execute(text("SELECT * FROM t WHERE id = :id"), {"id": item_id})  # parameterised: no finding
