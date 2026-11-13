#!/bin/sh
# 공용 스킬 동기화: VibeHub의 /api/shared-skills 피드를 받아
# .claude/skills/<slug>/SKILL.md 와 .codex/skills/<slug>/SKILL.md 로 저장합니다.
# 추가/갱신만 수행하며, 로컬 스킬을 삭제하지 않습니다.
set -eu

normalize_hub_url() {
  value="$(printf '%s' "$1" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
  case "$value" in
    \"*\") value="${value#\"}"; value="${value%\"}" ;;
    \'*\') value="${value#\'}"; value="${value%\'}" ;;
  esac
  value="$(printf '%s' "$value" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
  if [ -n "$value" ] && [ "$value" != "__MINIAPP_HUB_URL__" ]; then
    printf '%s\n' "$value"
  fi
}

read_env_base_key() {
  key="$1"
  [ -f ".env.base" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="$(printf '%s' "$line" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
    case "$line" in
      ''|\#*) continue ;;
      export\ *) line="${line#export }" ;;
    esac
    case "$line" in
      "$key="*)
        value="${line#*=}"
        normalize_hub_url "$value"
        return 0
        ;;
    esac
  done < ".env.base"
}

HUB_URL="$(normalize_hub_url "${MINIAPP_HUB_URL:-}")"
if [ -z "$HUB_URL" ]; then
  HUB_URL="$(read_env_base_key MINIAPP_HUB_URL)"
fi
if [ -z "$HUB_URL" ]; then
  HUB_URL="$(read_env_base_key VITE_MINIAPP_HUB_URL)"
fi
if [ -z "$HUB_URL" ]; then
  echo "공용 스킬 동기화 건너뜀: MINIAPP_HUB_URL 환경변수와 .env.base Hub URL이 없습니다." >&2
  exit 0
fi

FEED_URL="${HUB_URL%/}/api/shared-skills"

if command -v python3 >/dev/null 2>&1; then
  RUNNER=python3
elif command -v node >/dev/null 2>&1; then
  RUNNER=node
else
  echo "공용 스킬 동기화 실패: python3 또는 node가 필요합니다." >&2
  exit 1
fi

if command -v curl >/dev/null 2>&1; then
  PAYLOAD="$(curl -fsS --max-time 15 "$FEED_URL" 2>/dev/null || true)"
elif [ "$RUNNER" = python3 ]; then
  PAYLOAD="$(FEED_URL="$FEED_URL" python3 - <<'PY' || true
import os
import sys
import urllib.request

try:
    with urllib.request.urlopen(os.environ["FEED_URL"], timeout=15) as response:
        sys.stdout.write(response.read().decode("utf-8"))
except Exception:
    pass
PY
)"
else
  PAYLOAD="$(FEED_URL="$FEED_URL" node - <<'JS' || true
const controller = new AbortController();
const timer = setTimeout(() => controller.abort(), 15000);
fetch(process.env.FEED_URL, { signal: controller.signal })
  .then(async (response) => {
    if (response.ok) process.stdout.write(await response.text());
  })
  .catch(() => {})
  .finally(() => clearTimeout(timer));
JS
)"
fi
if [ -z "$PAYLOAD" ]; then
  echo "공용 스킬 동기화 건너뜀: 피드를 가져오지 못했습니다 ($FEED_URL)." >&2
  exit 0
fi

export SKILLS_JSON="$PAYLOAD"

if [ "$RUNNER" = python3 ]; then
  python3 - <<'PY' || true
import json, os, pathlib, re, sys

raw = os.environ.get("SKILLS_JSON", "")
try:
    data = json.loads(raw)
except json.JSONDecodeError:
    print("공용 스킬 동기화 건너뜀: 피드 응답을 해석할 수 없습니다.", file=sys.stderr)
    raise SystemExit(0)

slug_re = re.compile(r"^[a-z0-9][a-z0-9-]{0,127}$")
skills = data.get("skills", []) if isinstance(data, dict) else []
targets = [".claude/skills", ".codex/skills"]
created = updated = unchanged = 0
for skill in skills:
    if not isinstance(skill, dict):
        continue
    slug = skill.get("slug") or ""
    body = skill.get("body")
    if body is None or not slug_re.match(slug):
        continue
    new = body if body.endswith("\n") else body + "\n"
    for base in targets:
        path = pathlib.Path(base) / slug / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_text(encoding="utf-8") == new:
                unchanged += 1
                continue
            path.write_text(new, encoding="utf-8")
            updated += 1
        else:
            path.write_text(new, encoding="utf-8")
            created += 1
print(f"공용 스킬 동기화 완료: 추가 {created}, 갱신 {updated}, 변경없음 {unchanged}")
PY
else
  node - <<'JS' || true
const fs = require("fs");
const path = require("path");
let data;
try {
  data = JSON.parse(process.env.SKILLS_JSON || "");
} catch (e) {
  process.stderr.write("공용 스킬 동기화 건너뜀: 피드 응답을 해석할 수 없습니다.\n");
  process.exit(0);
}
const slugRe = /^[a-z0-9][a-z0-9-]{0,127}$/;
const skills = data && typeof data === "object" ? data.skills || [] : [];
const targets = [".claude/skills", ".codex/skills"];
let created = 0, updated = 0, unchanged = 0;
for (const s of skills) {
  if (!s || typeof s !== "object") continue;
  const slug = s.slug || "";
  const body = s.body;
  if (body == null || !slugRe.test(slug)) continue;
  const nb = body.endsWith("\n") ? body : body + "\n";
  for (const base of targets) {
    const p = path.join(base, slug, "SKILL.md");
    fs.mkdirSync(path.dirname(p), { recursive: true });
    if (fs.existsSync(p)) {
      if (fs.readFileSync(p, "utf8") === nb) { unchanged++; continue; }
      fs.writeFileSync(p, nb); updated++;
    } else {
      fs.writeFileSync(p, nb); created++;
    }
  }
}
console.log(`공용 스킬 동기화 완료: 추가 ${created}, 갱신 ${updated}, 변경없음 ${unchanged}`);
JS
fi
