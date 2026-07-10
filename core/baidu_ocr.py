"""百度智能云 OCR 封装。

读取全局配置 ~/.claude/config/baidu_ocr.json（api_key/secret_key）。
网络层带 FlClash fake-ip 兜底（DoH 解析真实 IP + SNI 直连），并自动缓存 access_token。
纯标准库，无第三方依赖，方便后续 PyInstaller 打包。

对外只暴露：
    ocr(image_path, endpoint=None, raw=False) -> str | dict
"""
import os
import sys
import json
import time
import base64
import socket
import ssl
import hashlib
import tempfile
import http.client
import urllib.request
import urllib.parse

CONFIG_PATH = os.path.expanduser("~/.claude/config/baidu_ocr.json")
TOKEN_CACHE = os.path.expanduser("~/.claude/config/.baidu_ocr_token_cache.json")
HOST = "aip.baidubce.com"

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 不走系统代理
_DOH = ["https://doh.pub/dns-query", "https://dns.alidns.com/resolve"]
_ip_cache = {}


def load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        raise RuntimeError(f"未找到百度OCR配置：{CONFIG_PATH}。请先填写 api_key/secret_key。")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    if not cfg.get("api_key") or not cfg.get("secret_key"):
        raise RuntimeError(f"百度OCR配置未填 key：{CONFIG_PATH}")
    return cfg


def _resolve_real_ip(host: str) -> str:
    """DoH 取真实 IP 绕 fake-ip；失败回退域名（系统解析）。"""
    if host in _ip_cache:
        return _ip_cache[host]
    for doh in _DOH:
        try:
            url = f"{doh}?name={host}&type=A"
            req = urllib.request.Request(url, headers={"accept": "application/dns-json"})
            with _OPENER.open(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            ips = [a["data"] for a in data.get("Answer", [])
                   if a.get("type") == 1 and a.get("data", "").count(".") == 3
                   and not a["data"].startswith("198.18.")]
            if ips:
                _ip_cache[host] = ips[0]
                return ips[0]
        except Exception:
            continue
    return host


def _post(path: str, query: str = "", data: bytes = None, timeout: int = 60) -> dict:
    """对 aip.baidubce.com 发 POST，直连真实 IP + SNI=域名。"""
    ip = _resolve_real_ip(HOST)
    ctx = ssl.create_default_context()
    sock = socket.create_connection((ip, 443), timeout=timeout)
    sssock = ctx.wrap_socket(sock, server_hostname=HOST)
    conn = http.client.HTTPSConnection(HOST, 443, timeout=timeout, context=ctx)
    conn.sock = sssock
    try:
        headers = {}
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request("POST", path + ("?" + query if query else ""), body=data, headers=headers)
        resp = conn.getresponse()
        return json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def get_token(force: bool = False) -> str:
    cfg = load_config()
    if not force and os.path.exists(TOKEN_CACHE):
        try:
            with open(TOKEN_CACHE, "r", encoding="utf-8") as f:
                cache = json.load(f)
            if cache.get("expires_at", 0) - time.time() > 3600:
                return cache["token"]
        except Exception:
            pass
    params = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": cfg["api_key"],
        "client_secret": cfg["secret_key"],
    })
    r = _post("/oauth/2.0/token", query=params)
    if "access_token" not in r:
        raise RuntimeError(f"获取百度 access_token 失败：{r}")
    token = r["access_token"]
    try:
        with open(TOKEN_CACHE, "w", encoding="utf-8") as f:
            json.dump({"token": token, "expires_at": time.time() + r.get("expires_in", 2592000)}, f)
        os.chmod(TOKEN_CACHE, 0o600)
    except Exception:
        pass
    return token


def ocr(image_path: str, endpoint: str = None, raw: bool = False, retries: int = 2,
        use_cache: bool = True):
    """识别一张图片。endpoint 默认取 config.default（accurate_basic 高精度）。

    use_cache=True 时按图片 md5+endpoint 缓存结���到临时目录，重复识别秒出。
    返回：raw=True 给原始 JSON；否则给 words_result 拼接的纯文本；出错给 {"error":...}。
    """
    cfg = load_config()
    endpoint = endpoint or cfg.get("default", "accurate_basic")
    if not os.path.exists(image_path):
        return {"error": f"图片不存在：{image_path}"}

    cache_dir = os.path.join(os.path.expanduser("~"), ".baoxiao-ocr", "ocr_cache")
    os.makedirs(cache_dir, exist_ok=True)
    cache_file = os.path.join(cache_dir, f"{_file_md5(image_path)}_{endpoint}.json")

    if use_cache and os.path.exists(cache_file):
        try:
            r = json.load(open(cache_file, encoding="utf-8"))
        except Exception:
            r = _call_baidu(image_path, endpoint, retries)
    else:
        r = _call_baidu(image_path, endpoint, retries)
        if use_cache and "words_result" in r:
            try:
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump(r, f, ensure_ascii=False)
            except Exception:
                pass

    if raw:
        return r
    if "error_code" in r:
        return {"error": r.get("error_msg"), "code": r.get("error_code")}
    if "error" in r:
        return r
    return "\n".join(w.get("words", "") for w in r.get("words_result", []))


def _file_md5(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _call_baidu(image_path: str, endpoint: str, retries: int = 2) -> dict:
    """实际调用百度 OCR（带重试），返回原始 JSON dict。"""
    with open(image_path, "rb") as f:
        img_b64 = base64.b64encode(f.read()).decode("utf-8")
    data = urllib.parse.urlencode({"image": img_b64}).encode("utf-8")
    last = None
    for attempt in range(retries + 1):
        try:
            token = get_token(force=attempt > 0)
            r = _post(f"/rest/2.0/ocr/v1/{endpoint}", query="access_token=" + token, data=data)
            if "error_code" in r and r.get("error_code") == 110 and attempt == 0:
                get_token(force=True)  # token 失效，刷新后重试
                continue
            last = r
            if "words_result" in r or "error_code" in r:
                break
        except Exception as e:
            last = {"error": str(e)}
            time.sleep(0.8)
    return last or {}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python -m core.baidu_ocr <图片> [接口名] [--raw]")
        sys.exit(0)
    raw = "--raw" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--raw"]
    result = ocr(args[0], args[1] if len(args) > 1 else None, raw=raw)
    print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=2))
