"""使用者設定。金鑰以 Windows DPAPI 加密，只有同一個 Windows 帳號解得開，不以明文存檔。"""
import base64
import ctypes
import json
import shutil

from . import HOME, ROOT


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(name, raw: bytes) -> bytes:
    crypt, kernel = ctypes.WinDLL("crypt32", use_last_error=True), ctypes.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    buffer, out = ctypes.create_string_buffer(raw, len(raw)), _Blob()
    source = _Blob(len(raw), ctypes.cast(buffer, ctypes.c_void_p))
    if not getattr(crypt, name)(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):   # 1：不跳出視窗
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel.LocalFree(out.data)


def _local() -> dict:
    """舊版把本地模型路徑寫在 finbaro.local.json，沿用為預設值。"""
    for folder in (HOME, ROOT):
        try:
            return json.loads((folder / "finbaro.local.json").read_text("utf-8-sig"))
        except (OSError, ValueError):
            continue
    return {}


LOCAL = _local()
DEFAULTS = dict(
    llm="local" if LOCAL.get("llm_model") else "off",       # off, local, ollama, openrouter, openai
    llm_model=LOCAL.get("llm_model", ""),
    llama_server=next(iter(LOCAL.get("llama_server", [])), "") or shutil.which("llama-server") or "",
    ollama_url="http://localhost:11434", ollama_model="",
    openrouter_model="", openai_url="", openai_model="",
    red_up=True, on_top=True,
    terms=0)                                                # 已同意的使用者同意書版本
SECRETS = ("fugle", "finnhub", "twelve", "openrouter", "openai")


class Settings:
    def __init__(self, store):
        self.store = store

    def __getitem__(self, name):
        value = self.store.get(f"option:{name}")
        return DEFAULTS[name] if value is None else value

    def __setitem__(self, name, value):
        assert name in DEFAULTS
        self.store.set(f"option:{name}", value)

    def secret(self, name) -> str:
        saved = self.store.get(f"secret:{name}")
        if not saved:
            return ""
        try:
            return _dpapi("CryptUnprotectData", base64.b64decode(saved)).decode("utf8")
        except (OSError, ValueError):       # 換了電腦或帳號，解不開就當作沒填
            return ""

    def set_secret(self, name, value):
        assert name in SECRETS
        value = value.strip()
        self.store.set(f"secret:{name}", base64.b64encode(_dpapi("CryptProtectData", value.encode())).decode() if value else "")
