from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response


router = APIRouter()

_REPO_ROOT = Path(__file__).resolve().parents[3]
_PREVIEW_ROOT = _REPO_ROOT / "Frontend-Preview"
_ALLOWED_STATIC_FILES = {
    "app.js": ("application/javascript; charset=utf-8", _PREVIEW_ROOT / "app.js"),
    "styles.css": ("text/css; charset=utf-8", _PREVIEW_ROOT / "styles.css"),
}
_HTML_FILE = _PREVIEW_ROOT / "index.html"
_PREVIEW_CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _security_headers(content_type: str) -> dict[str, str]:
    return {
        "Content-Type": content_type,
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Content-Security-Policy": _PREVIEW_CSP,
    }


@router.get("/preview", include_in_schema=False)
async def preview_root_redirect():
    return RedirectResponse(url="/preview/", status_code=307)


@router.get("/preview/", include_in_schema=False)
async def preview_index():
    if not _HTML_FILE.exists():
        raise HTTPException(status_code=404, detail="Preview index not found")
    html = _HTML_FILE.read_text(encoding="utf-8")
    return HTMLResponse(content=html, headers=_security_headers("text/html; charset=utf-8"))


@router.get("/preview/app-config.js", include_in_schema=False)
async def preview_runtime_config():
    body = (
        "window.__APP_CONFIG__ = Object.freeze({"
        'apiBase: "/api/v1",'
        'previewBase: "/preview"'
        "});"
    )
    return Response(content=body, headers=_security_headers("application/javascript; charset=utf-8"))


@router.get("/preview/api-config", include_in_schema=False)
async def preview_api_config():
    return JSONResponse(
        content={
            "preview_base": "/preview",
            "api_base": "/api/v1",
            "same_origin": True,
            "cors_required": False,
        },
        headers=_security_headers("application/json; charset=utf-8"),
    )


@router.get("/preview/{asset_name}", include_in_schema=False)
async def preview_asset(asset_name: str):
    asset = _ALLOWED_STATIC_FILES.get(asset_name)
    if asset is None:
        raise HTTPException(status_code=404, detail="Preview asset not found")
    content_type, path = asset
    if not path.exists():
        raise HTTPException(status_code=404, detail="Preview asset not found")
    return Response(
        content=path.read_text(encoding="utf-8"),
        headers=_security_headers(content_type),
    )
