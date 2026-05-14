#!/usr/bin/env bash
# lint-skills.sh - 校验 Segmentation Agent Skill Book 的完整性
#
# 检查项:
#   1. 每个 SKILL.md 含合法 YAML frontmatter (name / description / user-invocable / disable-model-invocation)
#   2. 所有内部 markdown 链接(.md / .yaml / .sh) 解析成功
#   3. 每个 SKILL.md 配有 references/ 与 evals/ 目录
#   4. 每个 evals/scenarios.yaml 含必填字段 (schema_version / skill / scenarios)
#   5. SKILL.md frontmatter 中的 name 与目录名一致
#
# 用法:
#   bash lint-skills.sh                 # 整书校验
#   bash lint-skills.sh --strict        # 任何 warning 也 fail
#
# 退出码: 0 = 全部通过; 非 0 = 校验失败

set -u
cd "$(dirname "$0")"

ROOT="."
STRICT="${1:-}"
ERRORS=0
WARNINGS=0

# ===== ANSI 颜色 =====
RED=$'\033[31m'; YEL=$'\033[33m'; GRN=$'\033[32m'; CLR=$'\033[0m'

err() {
  echo "${RED}ERROR${CLR}: $1"
  ERRORS=$((ERRORS + 1))
}
warn() {
  echo "${YEL}WARN${CLR}: $1"
  WARNINGS=$((WARNINGS + 1))
}
ok() {
  echo "${GRN}OK${CLR}: $1"
}

# ===== Check 1: frontmatter =====
check_frontmatter() {
  local file="$1"
  local first_line
  first_line=$(head -n 1 "$file")
  if [[ "$first_line" != "---" ]]; then
    err "$file: 缺少 frontmatter 起始 '---'"
    return 1
  fi

  local frontmatter
  frontmatter=$(awk '/^---$/{count++; if (count == 2) exit; next} count==1' "$file")

  for key in name description user-invocable disable-model-invocation; do
    if ! echo "$frontmatter" | grep -q "^${key}:"; then
      err "$file: frontmatter 缺字段 '$key'"
    fi
  done

  # name 与目录名一致 (SKILL.md 的情况)
  if [[ "$(basename "$file")" == "SKILL.md" ]]; then
    local dir_name name_value
    dir_name=$(basename "$(dirname "$file")")
    name_value=$(echo "$frontmatter" | grep '^name:' | sed -E 's/^name:[[:space:]]*//' | tr -d '"' | tr -d "'")
    if [[ "$name_value" != "$dir_name" ]] && [[ "$name_value" != "segmentation-shared" ]] && [[ "$name_value" != "segmentation-skill-book" ]]; then
      warn "$file: name='$name_value' 与目录名 '$dir_name' 不一致"
    fi
  fi
}

# ===== Check 2: 内部链接 =====
check_links() {
  python3 - <<'PY'
import re, os, sys
errors = 0
EXCLUDED_TOP_DIRS = {'./skill-creator', './node_modules', './.git'}
for dirpath, _, files in os.walk('.'):
    if any(dirpath.startswith(x) for x in EXCLUDED_TOP_DIRS):
        continue
    for f in files:
        if not f.endswith('.md'):
            continue
        full = os.path.join(dirpath, f)
        with open(full) as fh:
            content = fh.read()
        for m in re.finditer(r'\]\(([^)]+\.(md|yaml|sh))\)', content):
            link = m.group(1)
            if link.startswith('http'):
                continue
            target = os.path.normpath(os.path.join(dirpath, link))
            if not os.path.exists(target):
                print(f"\033[31mERROR\033[0m: {full} -> 链接失效: {link} (resolves to {target})")
                errors += 1
sys.exit(1 if errors > 0 else 0)
PY
  return $?
}

# ===== Check 3: 每个 SKILL.md 配 references/ + evals/ =====
check_skill_dirs() {
  for skill in core-skills/*/ feature-skills/*/; do
    [[ -d "$skill" ]] || continue
    skill="${skill%/}"
    if [[ ! -f "$skill/SKILL.md" ]]; then
      warn "$skill: 缺 SKILL.md"
      continue
    fi
    if [[ ! -d "$skill/references" ]]; then
      err "$skill: 缺 references/ 目录"
    elif ! find "$skill/references" -maxdepth 1 -name '*.md' | grep -q .; then
      warn "$skill/references: 目录存在但无 .md"
    fi
    if [[ ! -d "$skill/evals" ]]; then
      err "$skill: 缺 evals/ 目录"
    elif [[ ! -f "$skill/evals/scenarios.yaml" ]]; then
      err "$skill/evals: 缺 scenarios.yaml"
    fi
    if [[ ! -d "$skill/evals/fixtures" ]]; then
      warn "$skill: 缺 evals/fixtures/ 目录"
    fi
  done
}

# ===== Check 4: scenarios.yaml 必填字段 =====
check_scenarios_yaml() {
  python3 - <<'PY'
import sys, os, re
errors = 0
EXCLUDED_TOP_DIRS = {'./skill-creator', './node_modules', './.git'}
for dirpath, _, files in os.walk('.'):
    if any(dirpath.startswith(x) for x in EXCLUDED_TOP_DIRS):
        continue
    for f in files:
        if f != 'scenarios.yaml':
            continue
        full = os.path.join(dirpath, f)
        with open(full) as fh:
            content = fh.read()
        for key in ('schema_version:', 'skill:', 'description:', 'scenarios:'):
            if key not in content:
                print(f"\033[31mERROR\033[0m: {full} 缺字段 '{key}'")
                errors += 1
        # 至少 1 个 scenario
        if 'scenarios:' in content:
            # 简单数 "  - id:" 出现次数
            count = len(re.findall(r'^\s+- id:', content, re.MULTILINE))
            if count == 0:
                print(f"\033[33mWARN\033[0m: {full} 不含任何 - id: scenario")
sys.exit(1 if errors > 0 else 0)
PY
  return $?
}

# ===== 主流程 =====
echo "==> Linting Segmentation Agent Skill Book ..."
echo

echo "[1/4] Frontmatter check ..."
# 仅扫本 skill book 内的 SKILL.md (排除外部 skill 包如 skill-creator)
while IFS= read -r -d '' f; do
  check_frontmatter "$f"
done < <({ find . -maxdepth 1 -name 'SKILL.md' -print0; find ./shared ./core-skills ./feature-skills -name 'SKILL.md' -print0; } 2>/dev/null)

echo
echo "[2/4] Internal links check ..."
if check_links; then
  ok "all links resolve"
else
  ERRORS=$((ERRORS + 1))
fi

echo
echo "[3/4] Skill dir structure check (references/ + evals/) ..."
check_skill_dirs

echo
echo "[4/4] scenarios.yaml required fields check ..."
if check_scenarios_yaml; then
  ok "all scenarios.yaml have required fields"
fi

echo
echo "============================="
echo "Errors:   $ERRORS"
echo "Warnings: $WARNINGS"
echo "============================="

if [[ "$STRICT" == "--strict" ]] && [[ $WARNINGS -gt 0 ]]; then
  echo "${RED}FAIL${CLR} (strict mode: warnings fail)"
  exit 1
fi

if [[ $ERRORS -gt 0 ]]; then
  echo "${RED}FAIL${CLR}"
  exit 1
else
  echo "${GRN}PASS${CLR}"
  exit 0
fi
