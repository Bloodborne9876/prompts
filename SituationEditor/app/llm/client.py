# -*- coding: utf-8 -*-
"""LlmClient: OpenAI 互換 API (Strata / OpenRouter) の呼び出しと返答の JSON の読み取り"""
import json
import os
import re

import requests

from app.config import DATA_DIR


# ---------------------------------------------------------------- ローカルLLM (Strata 等の OpenAI 互換 API)
# 自然文の依頼 → LLM → JSON の下書き → 正規化して GUI に返す。登録 (data/*.json への保存) は GUI 側で人が確認してから行う。
# 種類 (character / outfit / situation) ごとの差分は LLM_KINDS に集約。refine (既存の改良) もここに足せば増やせる。
# プロンプト本文は data/<settings.llm.promptDir>/<kind>.md の "## system" / "## create" / "## refine" 節 ({{変数}} を置換)。
class LlmError(RuntimeError):
    pass


SECRETS_FILE = DATA_DIR / "secrets.json"   # API キー置き場 (git 管理外、/api/data からは読めない)
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
LLM_PROVIDERS = ("local", "openrouter")


def read_secrets() -> dict:
    try:
        return json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def llm_effective_cfg(settings: dict, provider: str = None) -> dict:
    """settings.llm からプロバイダ別の接続設定を組み立てる。
    local = settings.llm 直下 (Strata など)。openrouter = settings.llm.openrouter で上書き
    (temperature / maxTokens / timeoutSec は未指定なら直下の値を引き継ぐ)。
    OpenRouter の API キーは llm.openrouter.apiKey > 環境変数 OPENROUTER_API_KEY > data/secrets.json の openrouterApiKey"""
    llm = settings.get("llm") or {}
    prov = provider or llm.get("provider") or "local"
    if prov not in LLM_PROVIDERS:
        raise LlmError(f"不明な LLM プロバイダ: {prov}")
    if prov == "local":
        cfg = {k: v for k, v in llm.items() if k != "openrouter"}
    else:
        orc = llm.get("openrouter") or {}
        cfg = {k: llm[k] for k in ("temperature", "maxTokens", "timeoutSec") if k in llm}
        cfg.update({k: v for k, v in orc.items() if v not in (None, "")})
        cfg.setdefault("baseUrl", OPENROUTER_BASE_URL)
        cfg["apiKey"] = (orc.get("apiKey") or os.environ.get("OPENROUTER_API_KEY")
                         or read_secrets().get("openrouterApiKey") or "")
    cfg["provider"] = prov
    return cfg


class LlmClient:
    """OpenAI 互換 chat/completions の薄いクライアント (API 仕様差はここだけ直す)"""

    def __init__(self, cfg: dict):
        self.provider = cfg.get("provider") or "local"
        self.remote = self.provider != "local"
        self.base = (cfg.get("baseUrl") or "http://127.0.0.1:8080/v1").rstrip("/")
        self.model = cfg.get("model") or ""
        self.headers = {"Authorization": f"Bearer {cfg['apiKey']}"} if cfg.get("apiKey") else {}
        if self.provider == "openrouter":
            self.headers["X-Title"] = "SituationEditor"
        self.timeout = float(cfg.get("timeoutSec", 300))
        self.temperature = cfg.get("temperature", 0.7)
        self.max_tokens = int(cfg.get("maxTokens", 1500))
        # 推論モデルの思考量 (Strata: none / low / medium / high / xhigh)。空なら送らずサーバー既定。
        # OpenRouter はモデルによって知らない引数で 400 になるのでローカルだけ
        eff = str(cfg.get("reasoningEffort") or "").strip()
        self.reasoning_effort = eff if eff and not self.remote else ""
        # 思考トークンの上限 (Strata の reasoning_budget_tokens)。effort はプロンプトに「短く考えて」と足すだけで
        # 長い依頼では守られないため、上限で確実に打ち切る。未指定なら Strata は max_tokens の 3/4 まで考える
        try:
            budget = int(cfg.get("reasoningBudget") or 0)
        except (TypeError, ValueError):
            budget = 0
        self.reasoning_budget = budget if budget > 0 and not self.remote else 0

    def _gen_params(self) -> dict:
        p = {"temperature": self.temperature, "max_tokens": self.max_tokens}
        if self.reasoning_effort:
            p["reasoning_effort"] = self.reasoning_effort
        if self.reasoning_budget and self.reasoning_effort not in ("none", "off"):
            p["reasoning_budget_tokens"] = self.reasoning_budget
        return p

    def _request(self, method, path, timeout, **kw):
        try:
            return requests.request(method, self.base + path, headers=self.headers, timeout=timeout, **kw)
        except requests.ConnectionError:
            hint = "ネットワークを確認してください" if self.remote else "Strata が起動しているか確認してください"
            raise LlmError(f"LLM サーバーに接続できません ({self.base})。{hint}")
        except requests.Timeout:
            raise LlmError(f"LLM の応答がタイムアウトしました ({timeout:.0f}秒)")

    @staticmethod
    def _error_text(r):
        try:
            err = r.json().get("error")
            if isinstance(err, dict):
                return err.get("message") or json.dumps(err, ensure_ascii=False)
            if err:
                return str(err)
        except Exception:
            pass
        return r.text[:300]

    def models(self) -> list:
        r = self._request("GET", "/models", 10)
        if r.status_code >= 400:
            raise LlmError(f"LLM {r.status_code}: {self._error_text(r)}")
        return [m.get("id") for m in (r.json().get("data") or []) if m.get("id")]

    def check_key(self) -> dict:
        """OpenRouter の API キーを確かめる (/models はキー無しでも通るため)。戻り値は /key の data"""
        if not self.headers.get("Authorization"):
            raise LlmError("OpenRouter の API キーがありません (data/secrets.json の openrouterApiKey か環境変数 OPENROUTER_API_KEY)")
        r = self._request("GET", "/key", 10)
        if r.status_code >= 400:
            raise LlmError(f"OpenRouter {r.status_code}: {self._error_text(r)}")
        return r.json().get("data") or {}

    def resolve_model(self) -> str:
        """送信に使うモデル名。ローカルで未指定なら読み込まれている先頭のモデル"""
        if self.model:
            return self.model
        if self.remote:
            raise LlmError("OpenRouter のモデルが未指定です (設定タブの llm.openrouter.model か、LLM作成タブのモデル選択)")
        ids = self.models()
        if not ids:
            raise LlmError("LLM にモデルが読み込まれていません")
        self.model = ids[0]
        return self.model

    def chat_stream(self, messages: list, model: str):
        """自由会話を stream で問い合わせる。("text" | "think", 断片) を順に返し、最後に ("finish", 終了理由)。
        think は reasoning_content / reasoning で返す推論モデルの思考 (本文中の <think> は GUI 側で分ける)"""
        body = {"model": model, "messages": messages, "stream": True, **self._gen_params()}
        try:
            r = requests.post(self.base + "/chat/completions", headers=self.headers, json=body,
                              stream=True, timeout=(10, self.timeout))
        except requests.ConnectionError:
            hint = "ネットワークを確認してください" if self.remote else "Strata が起動しているか確認してください"
            raise LlmError(f"LLM サーバーに接続できません ({self.base})。{hint}")
        except requests.Timeout:
            raise LlmError(f"LLM の応答がタイムアウトしました ({self.timeout:.0f}秒)")
        with r:
            if r.status_code >= 400:
                raise LlmError(f"LLM {r.status_code}: {self._error_text(r)}")
            finish = ""
            try:
                for line in r.iter_lines(decode_unicode=False):
                    line = line.decode("utf-8", "replace").strip() if line else ""
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        continue
                    if obj.get("error"):
                        err = obj["error"]
                        raise LlmError("LLM: " + (err.get("message") if isinstance(err, dict) else str(err)))
                    ch = (obj.get("choices") or [{}])[0]
                    delta = ch.get("delta") or {}
                    think = delta.get("reasoning_content") or delta.get("reasoning")
                    if think:
                        yield "think", think
                    if delta.get("content"):
                        yield "text", delta["content"]
                    finish = ch.get("finish_reason") or finish
            except requests.RequestException as e:
                raise LlmError(f"LLM の応答が途中で切れました: {e}")
            yield "finish", finish

    def chat_json(self, messages: list, name: str, schema: dict):
        """JSON Schema で形を固定して1回問い合わせる。戻り値は (dict, 生の返答文字列, モデル名)"""
        model = self.resolve_model()
        body = {
            "model": model, "messages": messages, "stream": False, **self._gen_params(),
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": name, "schema": schema, "strict": True}},
        }
        r = self._request("POST", "/chat/completions", self.timeout, json=body)
        if r.status_code == 400 and ("response_format" in r.text or self.remote):
            # json_schema 非対応のサーバー向け: json_object で再試行 (形はプロンプトと正規化で担保)
            body["response_format"] = {"type": "json_object"}
            r = self._request("POST", "/chat/completions", self.timeout, json=body)
        if r.status_code >= 400 and ("valid JSON" in r.text or (self.remote and r.status_code == 400)):
            # Strata は生成を文法で縛らず事後に検証するだけなので、モデルが値の開き引用符を落とす
            # ("note":説明文") と 502 になり生の返答も返らない。検証なしで取り直して parse_llm_json で修復する
            print(f"[llm] {self._error_text(r)} → 検証なしで再試行", flush=True)
            body.pop("response_format", None)
            body["messages"] = _with_schema_directive(messages, schema)
            r = self._request("POST", "/chat/completions", self.timeout, json=body)
        if r.status_code >= 400:
            raise LlmError(f"LLM {r.status_code}: {self._error_text(r)}")
        data = r.json()
        try:
            content = data["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError):
            raise LlmError("LLM の返答に choices[0].message がありません")
        return parse_llm_json(content), content, data.get("model") or model


def _with_schema_directive(messages: list, schema: dict) -> list:
    """response_format を使わないとき、スキーマを system に書き足す"""
    directive = ("Return exactly one JSON object matching the JSON Schema below. "
                 "No Markdown, code fences or text outside the JSON.\nJSON Schema:\n"
                 + json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
    out = [dict(m) for m in messages]
    if out and out[0].get("role") == "system":
        out[0]["content"] = (out[0].get("content") or "") + "\n\n" + directive
    else:
        out.insert(0, {"role": "system", "content": directive})
    return out


def repair_llm_json(s: str) -> str:
    """ローカルLLMがよく出す崩れを直す: 値の開き引用符の欠落 ("note":説明") と不正なエスケープ (\\( など)"""
    # "key": の直後が JSON の値の始まりでない (日本語などの文字) なら開き引用符を補う
    s = re.sub(r'("(?:[^"\\\n]|\\.)*"[ \t]*:[ \t]*)(?=[^\s"\[\{\-0-9tfn])', r'\1"', s)
    # JSON のエスケープにならないバックスラッシュは文字として残す (\\ の組は消費して保持)
    return re.sub(r'\\\\|\\(?!["\\/bfnrtu])', lambda m: m.group(0) if m.group(0) == "\\\\" else "\\\\", s)


def parse_llm_json(text: str) -> dict:
    """返答から JSON オブジェクトを取り出す (思考タグ・コードフェンス・前後の文は無視、軽い崩れは修復)"""
    s = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s).strip()
    cands = [s, s[s.find("{"):s.rfind("}") + 1] if "{" in s else ""]
    for cand in cands + [repair_llm_json(c) for c in cands if c]:
        if not cand:
            continue
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    raise LlmError("LLM の返答を JSON として読めませんでした: " + (text or "")[:200])
