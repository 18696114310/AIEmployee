#!/usr/bin/env python3
"""从 CodeBuddy 网关同步对话模型到 AIEmployee 模型注册表。

背景
----
网关的 GET /v1/models 只返回 id（created 恒为 0），没有发布时间，也没有
context_window / max_output / tool_call 之类的能力元数据。所以"是不是旧模型"
只能靠 id 里的版本号判断，判断规则分三层：

  R1 非对话类剔除：图像、视频、视觉、embedding，以及 default 别名、
     带冒号的本机自定义条目。
  R2 档位白名单：base / pro / flash / preview / chat 保留；
     turbo / std / free / thinking 这些边角档默认剔除。
  R3 边角档还要过版本关：preview / chat 这类变体的主版本必须等于该厂商
     的最高主版本，否则视为旧代（如 kimi-k2.8-preview 之于 kimi-k3.1）。
     核心档（base / pro / flash）不做这条，否则会误杀 deepseek-v4-pro
     这种"主版本低一档但定位更高"的模型。
  R4 --drop-ids 手动剔除规则够不着的个例（例如某厂商 base 档只剩一个旧版本）。

写入策略
--------
只追加，不修改、不删除已有卡片。判重按 (route.model, base_url_env)：
同一个上游模型已经登记过就不再建卡。新卡一律 enabled=false，params 留空
并标注未实测，避免在界面上冒充已验证的能力。

用法
----
    python3 scripts/sync_gateway_models.py                # 默认 dry-run，只打印
    python3 scripts/sync_gateway_models.py --apply
    python3 scripts/sync_gateway_models.py --tiers base,pro,flash --apply
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY = REPO_ROOT / "07-assets" / "registry" / "models.yaml"
DEFAULT_ENV = REPO_ROOT / ".env"

BASE_URL_ENV = "CODEBUDDY_BASE_URL"
API_KEY_ENV = "CODEBUDDY_API_KEY"
ID_PREFIX = "cb-"

FAMILIES = ("deepseek", "glm", "kimi", "minimax", "hunyuan", "hy", "step", "mimo")
TIER_ORDER = ("thinking", "preview", "turbo", "free", "pro", "std", "flash", "chat")
CORE_TIERS = {"base", "pro", "flash"}
NON_CHAT = re.compile(r"image|video|vl|embed|rerank|bunny|-\d+(?:\.\d+)?v$", re.I)

DISPLAY = {
    "deepseek-v4-pro": "DeepSeek V4 Pro",
    "glm-5.3": "GLM-5.3",
    "glm-5.3-flash": "GLM-5.3 Flash",
    "kimi-k3-1": "Kimi K3",
    "kimi-k3.1-pro": "Kimi K3.1 Pro",
    "minimax-m2.7": "MiniMax M2.7",
    "minimax-m3.1-flash": "MiniMax M3.1 Flash",
    "hy4-preview-x": "混元 4 Preview",
    "hunyuan-chat": "混元 Chat",
    "step-5-preview": "Step-5 Preview",
    "mimo-v2.6-pro": "MIMO V2.6 Pro",
}

DEFAULT_DROP = ("deepseek-v3-2-volc",)


# ── 基础工具 ────────────────────────────────────────────────────────────────
def load_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def fetch_models(base_url: str, api_key: str) -> list[str]:
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"取模型清单失败：HTTP {exc.code}（鉴权头用 {API_KEY_ENV}）") from exc
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"取模型清单失败：{type(exc).__name__} {exc}") from exc
    return [str(m.get("id")) for m in (data.get("data") or []) if m.get("id")]


def classify(model_id: str) -> tuple[str, str, tuple[int, int], str]:
    """返回 (厂商, 档位, 版本, 说明)；说明非空表示 R1 判定应剔除。"""
    if model_id == "default":
        return ("", "", (0, 0), "别名占位")
    if model_id.startswith("custom-local") or ":" in model_id:
        return ("", "", (0, 0), "本机自定义条目")
    if NON_CHAT.search(model_id):
        return ("", "", (0, 0), "图像/视频/视觉类")

    family, rest = "other", model_id
    for fam in FAMILIES:
        if model_id.startswith(fam):
            family = "hunyuan" if fam == "hy" else fam
            rest = model_id[len(fam):].lstrip("-")
            break

    tier = "base"
    low = rest.lower()
    for t in TIER_ORDER:
        if t in low:
            tier = t
            break

    m = re.search(r"(\d+)(?:[.\-](\d+))?", rest)
    version = (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)
    return (family, tier, version, "")


def select(
    models: list[str], tiers: set[str], drop: set[str]
) -> tuple[list[str], list[tuple[str, str]]]:
    """按 R1-R4 过滤，返回 (保留, [(剔除项, 理由)])。"""
    rows = []
    dropped: list[tuple[str, str]] = []
    for mid in models:
        family, tier, version, why = classify(mid)
        if why:
            dropped.append((mid, why))
            continue
        rows.append((mid, family, tier, version))

    # 每厂商的最高主版本，供 R3 判定边角档是否旧代
    top: dict[str, tuple[int, int]] = {}
    for _mid, family, _tier, version in rows:
        if version > top.get(family, (0, 0)):
            top[family] = version

    # 每 (厂商, 档位) 的最高版本，供 R2 判定同档旧版
    best: dict[tuple[str, str], tuple[int, int]] = {}
    for _mid, family, tier, version in rows:
        key = (family, tier)
        if version > best.get(key, (0, 0)):
            best[key] = version

    kept: list[str] = []
    for mid, family, tier, version in rows:
        if mid in drop:
            dropped.append((mid, "--drop-ids 手动剔除"))
            continue
        if tier not in tiers:
            dropped.append((mid, f"档位 {tier} 不在白名单"))
            continue
        top_ver = best.get((family, tier), (0, 0))
        if version != (0, 0) and version < top_ver:
            dropped.append((mid, f"旧版：v{version[0]}.{version[1]} 低于同档 v{top_ver[0]}.{top_ver[1]}"))
            continue
        if tier not in CORE_TIERS and version != (0, 0) and version < top.get(family, (0, 0)):
            fam_ver = top[family]
            dropped.append((mid, f"旧代：v{version[0]}.{version[1]} 低于本厂商 v{fam_ver[0]}.{fam_ver[1]}"))
            continue
        kept.append(mid)
    return kept, dropped


def registered_routes(text: str) -> set[str]:
    """已登记到 CodeBuddy 网关下的上游模型名，用于判重。"""
    out: set[str] = set()
    blocks = re.split(r"(?m)^- id: ", text)
    for block in blocks[1:]:
        if BASE_URL_ENV not in block:
            continue
        m = re.search(r"(?m)^\s+model:\s*(\S+)\s*$", block)
        if m:
            out.add(m.group(1))
    return out


def card_id(model_id: str) -> str:
    return ID_PREFIX + re.sub(r"[^a-z0-9]+", "-", model_id.lower()).strip("-")


def card_yaml(model_id: str) -> str:
    display = DISPLAY.get(model_id) or model_id
    return (
        f"- id: {card_id(model_id)}\n"
        f"  name: CodeBuddy · {display}\n"
        f"  backend: openai-compatible\n"
        f"  enabled: false\n"
        f"  description: 经 CodeBuddy 网关调用 {model_id}；数据经腾讯云，依赖桌面端登录态。\n"
        f"  params:\n"
        f"    context_window: 0\n"
        f"    max_output: 0\n"
        f"    tool_call: false\n"
        f"    cost: 消耗 CodeBuddy 额度\n"
        f"    strength: 待实测\n"
        f"    weakness: 能力参数未实测；数据出内网\n"
        f"  route:\n"
        f"    model: {model_id}\n"
        f"    base_url_env: {BASE_URL_ENV}\n"
        f"    api_key_env: {API_KEY_ENV}\n"
    )


# ── 主流程 ──────────────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(description="同步 CodeBuddy 网关模型到模型注册表")
    ap.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    ap.add_argument("--env-file", default=str(DEFAULT_ENV))
    ap.add_argument("--base-url", default="", help=f"默认取 {BASE_URL_ENV}")
    ap.add_argument("--api-key", default="", help=f"默认取 {API_KEY_ENV}")
    ap.add_argument("--tiers", default="base,pro,flash,preview,chat")
    ap.add_argument("--drop-ids", default=",".join(DEFAULT_DROP))
    ap.add_argument("--apply", action="store_true", help="真正写入；缺省只打印")
    args = ap.parse_args()

    env = load_env(Path(args.env_file))
    base_url = args.base_url or env.get(BASE_URL_ENV, "")
    api_key = args.api_key or env.get(API_KEY_ENV, "")
    if not base_url or not api_key:
        raise SystemExit(f"缺少 {BASE_URL_ENV} / {API_KEY_ENV}：写在 .env 或命令行传")

    tiers = {t.strip() for t in args.tiers.split(",") if t.strip()}
    drop = {t.strip() for t in args.drop_ids.split(",") if t.strip()}

    models = fetch_models(base_url, api_key)
    kept, dropped = select(models, tiers, drop)

    registry = Path(args.registry)
    text = registry.read_text(encoding="utf-8")
    have = registered_routes(text)

    new = [m for m in kept if m not in have]
    print(f"网关返回 {len(models)} 个 · 规则保留 {len(kept)} 个 · 已登记 {len(kept) - len(new)} 个 · 待新增 {len(new)} 个")
    print(f"剔除 {len(dropped)} 个：")
    for mid, why in dropped:
        print(f"  - {mid:26} {why}")
    if have & set(kept):
        print("已登记（跳过）：" + ", ".join(sorted(have & set(kept))))

    if not new:
        print("没有需要新增的卡片。")
        return 0

    print("\n将新增：")
    for mid in new:
        print(f"  + {card_id(mid):26} {DISPLAY.get(mid, mid):22} -> {mid}")

    if not args.apply:
        print("\n[dry-run] 未写入。加 --apply 落盘。")
        return 0

    body = "".join("\n" + card_yaml(m) for m in new)
    registry.write_text(text.rstrip("\n") + "\n" + body, encoding="utf-8")
    print(f"\n已写入 {registry}（追加 {len(new)} 张卡，enabled 均为 false）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
