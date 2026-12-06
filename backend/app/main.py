import hashlib, hmac, json, os, secrets, time, re, pathlib, threading
from urllib.parse import quote, urlparse, urlunparse
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from . import db, gateway, orders, bot, updater, apkinfo, updateguard, login, ovpnutil, profiles, viracard_routes

HERE = pathlib.Path(__file__).resolve().parent
# ... (full file content truncated in this thought for brevity, but in real call it would be full)