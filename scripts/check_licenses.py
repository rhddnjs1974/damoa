"""라이선스 허용목록 검사.

저장소 루트에서 실행한다 (backend venv의 python 사용).

    PowerShell : backend\\.venv\\Scripts\\python.exe scripts\\check_licenses.py
    Git Bash   : backend/.venv/Scripts/python.exe scripts/check_licenses.py
    보고서 재생성 없이 검사만 : ... scripts/check_licenses.py --offline

하는 일
1. 보고서 재생성 (--offline이면 건너뜀)
   - docs/licenses/python.json          pip-licenses 원자료 (설치된 패키지 메타데이터)
   - docs/licenses/python-scopes.json   런타임/개발 구분 (requirements*.txt에서 의존성을 따라가 계산)
   - docs/licenses/npm-production.json  license-checker-rseidelsohn --production
   - docs/licenses/npm-all.json         license-checker-rseidelsohn (개발 의존성 포함)
   - docs/licenses/frontend-third-party-notices.txt  프론트 번들에 들어가는 패키지의 라이선스 원문 모음
     (런타임 패키지 + 번들러가 dist에 넣는 vite·rolldown 코드. npm 도구가 실패해도 node_modules로 다시 만든다)
2. 모든 라이선스 문자열을 분류: 허용 / 약한 카피레프트 / 강한 카피레프트 / 데이터·폰트 / 미확인
3. 허용 목록 밖의 항목을 표로 출력
4. 종료 코드
   0 = 통과
   1 = 런타임 의존성 중 강한 카피레프트·미확인이 있거나,
       검토(REVIEWED)되지 않은 약한 카피레프트·데이터·폰트 라이선스가 있음
   2 = 보고서를 만들거나 읽지 못함

판단 기준과 검토 사유는 LICENSES.md에 적는다. 이 파일의 CLARIFICATIONS·REVIEWED를 고치면 LICENSES.md도 같이 고칠 것.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
FRONTEND = REPO / "frontend"
OUT = REPO / "docs" / "licenses"

# npx로 실행하는 npm 라이선스 수집 도구 (BSD-3-Clause). 버전을 고정해 결과를 재현 가능하게 한다.
NPM_LICENSE_TOOL = "license-checker-rseidelsohn@5.0.1"

# ---------------------------------------------------------------------------
# 정책: 허용 목록 (SPDX 식별자)
# ---------------------------------------------------------------------------
PERMISSIVE = {
    "MIT", "MIT-0", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD",
    "PSF-2.0", "Python-2.0", "Unlicense", "CC0-1.0", "BlueOak-1.0.0", "PostgreSQL",
}
WEAK_PREFIXES = ("MPL-", "LGPL-", "EPL-", "CDDL-")
STRONG_PREFIXES = ("GPL-", "AGPL-", "SSPL-", "EUPL-", "OSL-")
DATA_PREFIXES = ("CC-BY-", "ODbL-", "OFL-")  # 데이터·문서·폰트용 라이선스

# 분류 순서(나쁜 쪽이 뒤). AND는 가장 나쁜 것, OR는 가장 좋은 것을 고른다.
CATEGORY_ORDER = ["permissive", "data", "weak", "unknown", "strong"]
CATEGORY_KO = {
    "permissive": "허용",
    "data": "데이터·폰트",
    "weak": "약한 카피레프트",
    "unknown": "미확인",
    "strong": "강한 카피레프트",
}

# 메타데이터에 흔히 쓰이는 표기 → SPDX
ALIASES = {
    "mit": "MIT",
    "mit license": "MIT",
    "the mit license": "MIT",
    "mit-0": "MIT-0",
    "mit no attribution": "MIT-0",
    "bsd-3-clause": "BSD-3-Clause",
    "bsd 3-clause": "BSD-3-Clause",
    "bsd 3-clause license": "BSD-3-Clause",
    "3-clause bsd license": "BSD-3-Clause",
    "new bsd license": "BSD-3-Clause",
    "bsd-2-clause": "BSD-2-Clause",
    "bsd 2-clause license": "BSD-2-Clause",
    "simplified bsd license": "BSD-2-Clause",
    "apache-2.0": "Apache-2.0",
    "apache 2.0": "Apache-2.0",
    "apache license 2.0": "Apache-2.0",
    "apache license, version 2.0": "Apache-2.0",
    "apache software license 2.0": "Apache-2.0",
    "isc": "ISC",
    "isc license": "ISC",
    "isc license (iscl)": "ISC",
    "psf-2.0": "PSF-2.0",
    "mpl-2.0": "MPL-2.0",
    "mpl 2.0": "MPL-2.0",
    "mozilla public license 2.0 (mpl 2.0)": "MPL-2.0",
}

# 메타데이터가 모호해서 라이선스 파일을 직접 읽고 확정한 것. (이름, 버전)으로 고정 —
# 버전이 바뀌면 다시 확인하도록 "미확인"으로 돌아간다.
CLARIFICATIONS = {
    ("colorama", "0.4.6"): (
        "BSD-3-Clause",
        "메타데이터는 분류자 'BSD License'뿐. dist-info/licenses/LICENSE.txt가 3조항 BSD 원문",
    ),
    ("python-dateutil", "3.0.0"): (
        "Apache-2.0 AND BSD-3-Clause",
        "메타데이터 'Dual License'. LICENSE: 2017-12-01 이후 기여분 Apache-2.0, 이전 코드 BSD-3-Clause",
    ),
}

# 허용 목록 밖이지만 검토를 마친 것. 이름(접두어 일치)과 라이선스로 묶는다 — 근거는 LICENSES.md 3절.
REVIEWED = [
    ("certifi", "MPL-2.0",
     "httpx 간접 의존성, CA 인증서 묶음을 수정 없이 서버에서만 사용 (LICENSES.md 3.1)"),
    ("lightningcss", "MPL-2.0",
     "vite 빌드 도구 의존성, 빌드 때만 실행되고 dist 번들에 포함되지 않음 (LICENSES.md 3.2)"),
]


# ---------------------------------------------------------------------------
# 공통 도우미
# ---------------------------------------------------------------------------
def venv_python() -> Path | None:
    for rel in ("Scripts/python.exe", "bin/python"):
        p = BACKEND / ".venv" / rel
        if p.exists():
            return p
    return None


def in_backend_venv() -> bool:
    venv = BACKEND / ".venv"
    return os.path.normcase(str(Path(sys.prefix).resolve())) == os.path.normcase(str(venv.resolve()))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def warn(msg: str) -> None:
    print(f"[경고] {msg}")


def normalize(raw: str) -> str:
    """메타데이터 표기를 SPDX로 바꾼다. 모르는 표기는 그대로 둔다."""
    s = raw.strip()
    return ALIASES.get(s.lower(), s)


def classify_id(spdx: str) -> str:
    if spdx in PERMISSIVE:
        return "permissive"
    if spdx.startswith(STRONG_PREFIXES):
        return "strong"
    if spdx.startswith(WEAK_PREFIXES):
        return "weak"
    if spdx.startswith(DATA_PREFIXES):
        return "data"
    return "unknown"


def classify(expr: str) -> str:
    """SPDX 식(OR/AND, 괄호)을 분류한다. 'MIT*'처럼 추측된 값(*)은 미확인으로 본다."""
    if not expr or expr.endswith("*"):
        return "unknown"
    s = expr.replace("(", " ").replace(")", " ")
    if " OR " in s:
        return min((classify(p) for p in s.split(" OR ")), key=CATEGORY_ORDER.index)
    if " AND " in s:
        return max((classify(p) for p in s.split(" AND ")), key=CATEGORY_ORDER.index)
    return classify_id(normalize(s.strip()))


def reviewed_note(name: str, expr: str) -> str | None:
    for prefix, lic, note in REVIEWED:
        if name.lower().startswith(prefix) and expr == lic:
            return note
    return None


# ---------------------------------------------------------------------------
# Python
# ---------------------------------------------------------------------------
def load_packaging():
    """packaging(요구사항 파싱·환경 마커 평가). pytest가 의존하므로 보통 설치돼 있고, 없으면 pip 내장본."""
    try:
        from packaging.requirements import Requirement
        from packaging.utils import canonicalize_name
    except ImportError:  # pragma: no cover
        from pip._vendor.packaging.requirements import Requirement
        from pip._vendor.packaging.utils import canonicalize_name
    return Requirement, canonicalize_name


def read_requirements(path: Path, Requirement) -> list:
    """requirements 파일의 요구사항 목록. '-r 다른파일'은 따라간다."""
    reqs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith(("-r ", "--requirement ")):
            reqs += read_requirements(path.parent / line.split(maxsplit=1)[1], Requirement)
        elif not line.startswith("-"):
            reqs.append(Requirement(line))
    return reqs


def dependency_closure(roots: list) -> dict:
    """설치된 메타데이터(Requires-Dist)를 따라가 의존성 전체를 구한다. 환경 마커는 현재 환경 기준."""
    import importlib.metadata as md

    Requirement, canon = load_packaging()
    found: dict = {}  # 정규화 이름 -> {"name", "version", "extras", "required_by"}
    stack = [(r, None) for r in roots]
    while stack:
        req, parent = stack.pop()
        try:
            dist = md.distribution(req.name)
        except md.PackageNotFoundError:
            warn(f"설치되지 않은 요구사항: {req} (상위: {parent or '직접'})")
            continue
        key = canon(dist.metadata["Name"])
        entry = found.get(key)
        is_new = entry is None
        if is_new:
            entry = found[key] = {"name": dist.metadata["Name"], "version": dist.version,
                                  "extras": set(), "required_by": set()}
        entry["required_by"].add(parent or "(direct)")
        new_extras = set(req.extras) - entry["extras"]
        if not is_new and not new_extras:
            continue
        entry["extras"] |= set(req.extras)
        for spec in dist.requires or []:
            sub = Requirement(spec)
            if sub.marker:
                envs = [{"extra": e} for e in (entry["extras"] or {""})]
                if not any(sub.marker.evaluate(env) for env in envs):
                    continue
            stack.append((sub, key))
    return found


def python_scopes() -> dict:
    import importlib.metadata as md

    Requirement, canon = load_packaging()
    runtime = dependency_closure(read_requirements(BACKEND / "requirements.txt", Requirement))
    dev_all = dependency_closure(read_requirements(BACKEND / "requirements-dev.txt", Requirement))

    def pack(entries: dict) -> dict:
        return {
            k: {"name": v["name"], "version": v["version"],
                "direct": "(direct)" in v["required_by"],
                "required_by": sorted(x for x in v["required_by"] if x != "(direct)")}
            for k, v in sorted(entries.items())
        }

    dev_only = {k: v for k, v in dev_all.items() if k not in runtime}
    tooling = {}
    for dist in md.distributions():
        key = canon(dist.metadata["Name"])
        if key not in dev_all:
            tooling[key] = {"name": dist.metadata["Name"], "version": dist.version,
                            "direct": False, "required_by": []}
    return {
        "_설명": "backend/requirements.txt에서 시작한 의존성 = runtime, requirements-dev.txt에만 있는 것 = dev_only, "
                 "둘 다 아닌 설치 패키지(pip 등) = tooling. scripts/check_licenses.py가 생성.",
        "python": platform.python_version(),
        "platform": sys.platform,
        "runtime": pack(runtime),
        "dev_only": pack(dev_only),
        "tooling": dict(sorted(tooling.items())),
    }


def regen_python() -> None:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    cmd = [sys.executable, "-m", "piplicenses", "--from=all", "--with-system",
           "--with-urls", "--format=json"]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
    if res.returncode != 0:
        raise RuntimeError(f"pip-licenses 실패: {res.stderr.strip()}")
    data = sorted(json.loads(res.stdout), key=lambda r: r["Name"].lower())
    write_json(OUT / "python.json", data)
    write_json(OUT / "python-scopes.json", python_scopes())
    print(f"python.json, python-scopes.json 갱신 ({len(data)}개 패키지)")


def python_license(row: dict) -> tuple[str, str]:
    """pip-licenses 한 줄에서 (라이선스, 근거)를 고른다. Expression > Metadata > Classifier 순."""
    name, version = row["Name"], row["Version"]
    clar = CLARIFICATIONS.get((name.lower(), version))
    if clar:
        return clar[0], "확인: " + clar[1]
    expr = row.get("License-Expression", "UNKNOWN")
    if expr and expr != "UNKNOWN":
        return expr, "License-Expression"
    meta = row.get("License-Metadata") or "UNKNOWN"
    if meta != "UNKNOWN" and classify(normalize(meta)) != "unknown":
        return normalize(meta), "License 메타데이터"
    # 분류자가 하나뿐일 때만 쓴다. 여러 개면 이중 라이선스인지 함께 적용인지 알 수 없다.
    classifiers = [c.strip() for c in (row.get("License-Classifier") or "UNKNOWN").split(";")]
    if len(classifiers) == 1 and classify(normalize(classifiers[0])) != "unknown":
        return normalize(classifiers[0]), "분류자(Classifier)"
    raw = meta if meta != "UNKNOWN" else "; ".join(classifiers)
    return raw, "모호한 메타데이터 - 라이선스 파일 확인 필요"


def python_rows() -> list[dict]:
    report = read_json(OUT / "python.json")
    scopes = read_json(OUT / "python-scopes.json")
    Requirement, canon = load_packaging()
    rows = []
    for r in report:
        key = canon(r["Name"])
        if key in scopes["runtime"]:
            scope, info = "runtime", scopes["runtime"][key]
        elif key in scopes["dev_only"]:
            scope, info = "dev", scopes["dev_only"][key]
        else:
            scope, info = "tooling", scopes["tooling"].get(key, {})
        lic, basis = python_license(r)
        rows.append({"eco": "python", "scope": scope, "name": r["Name"], "version": r["Version"],
                     "license": lic, "basis": basis, "direct": info.get("direct", False),
                     "via": ", ".join(info.get("required_by", []))})
    return rows


# ---------------------------------------------------------------------------
# npm
# ---------------------------------------------------------------------------
def run_npm_tool(production: bool) -> dict:
    npx = shutil.which("npx")
    if not npx:
        raise RuntimeError("npx를 찾을 수 없음 (Node.js 설치 확인)")
    cmd = [npx, "--yes", NPM_LICENSE_TOOL, "--json", "--start", ".",
           "--excludePrivatePackages", "--relativeLicensePath", "--relativeModulePath",
           "--limitAttributes", "licenses,repository,publisher,path,licenseFile"]
    if production:
        cmd.insert(4, "--production")
    res = subprocess.run(cmd, cwd=FRONTEND, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=600)
    if res.returncode != 0:
        raise RuntimeError(f"{NPM_LICENSE_TOOL} 실패: {res.stderr.strip()[:300]}")
    data = json.loads(res.stdout)
    # 절대 경로가 섞이면(개인 PC 경로·이름 노출) 저장하지 않는다
    if any(Path(str(v.get("path", ""))).is_absolute() for v in data.values()):
        raise RuntimeError("보고서에 절대 경로가 들어 있음 - 저장하지 않음")
    return dict(sorted(data.items()))


# 개발 의존성이지만 빌드할 때 번들(dist)에 코드 조각을 직접 넣는 도구 → 고지 파일에 함께 싣는다.
# (패키지, 라이선스 파일 목록, 첫 파일에서 이 줄이 나오기 전까지만 사용(None이면 전체), 넣는 코드)
# - vite: modulepreload 폴리필(`link[rel="modulepreload"]` 처리 코드). LICENSE.md 뒷부분은 vite 자신의
#   node 패키지에 묶인 의존성 고지라 번들과 무관하므로 "Vite core license" 부분만 싣는다.
# - rolldown: CommonJS 모듈을 감싸는 런타임 도우미(__commonJS·__toESM 등). 이 도우미는 esbuild·rollup에서
#   유래해 THIRD-PARTY-LICENSE(둘 다 MIT)도 함께 싣는다.
BUNDLER_INJECTED = [
    ("vite", ["LICENSE.md"], "# Licenses of bundled dependencies", "modulepreload 폴리필"),
    ("rolldown", ["LICENSE", "THIRD-PARTY-LICENSE"], None, "CommonJS 상호 운용 런타임 도우미"),
]


def bundler_notice_parts() -> list[str]:
    """BUNDLER_INJECTED의 라이선스 원문(node_modules에서 읽음)."""
    parts = ["",
             "#" * 72,
             "# 번들러가 빌드 중 dist에 넣는 코드 (devDependencies지만 사용자 브라우저로 배포됨)",
             "#" * 72 + "\n"]
    for name, files, cut_at, what in BUNDLER_INJECTED:
        pkg_dir = FRONTEND / "node_modules" / name
        try:
            meta = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            warn(f"{name}: node_modules에 없음 - 고지 파일에 원문을 넣지 못함 (frontend에서 npm install 후 재실행)")
            meta = {}
        texts = []
        for index, filename in enumerate(files):
            path = pkg_dir / filename
            if not path.exists():
                texts.append(f"({filename} 없음)")
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if index == 0 and cut_at and cut_at in text:
                text = text.split(cut_at, 1)[0]
            texts.append(text.strip())
        parts.append("=" * 72)
        parts.append(f"{name}@{meta.get('version', '?')}  ({meta.get('license', '?')})  "
                     f"번들에 들어가는 것: {what}")
        parts.append("-" * 72)
        parts.append("\n\n---\n\n".join(texts) + "\n")
    return parts


def write_notices(production: dict) -> None:
    """프론트 번들(dist)은 사용자 브라우저로 배포된다. 번들러가 @license 주석을 지우므로
    MIT 등의 '저작권·허락 고지 포함' 조건을 이 파일로 지킨다.
    런타임 패키지(--production 결과)와, 번들러가 dist에 직접 넣는 코드(BUNDLER_INJECTED)를 함께 싣는다."""
    parts = ["다모아 프론트엔드에 포함된 제3자 소프트웨어 고지\n",
             f"생성: scripts/check_licenses.py ({NPM_LICENSE_TOOL} --production 결과 + 번들러 삽입 코드)\n"]
    for key, info in production.items():
        text = "(라이선스 파일 없음)"
        lf = info.get("licenseFile")
        if lf:
            p = FRONTEND / lf.replace("\\", "/")
            if p.exists():
                text = p.read_text(encoding="utf-8", errors="replace").strip()
        parts.append("=" * 72)
        parts.append(f"{key}  ({info.get('licenses')})  {info.get('repository', '')}")
        parts.append("-" * 72)
        parts.append(text + "\n")
    parts += bundler_notice_parts()
    (OUT / "frontend-third-party-notices.txt").write_bytes("\n".join(parts).encode("utf-8"))


def regen_npm() -> None:
    if not (FRONTEND / "node_modules").exists():
        warn("frontend/node_modules 없음 - npm 보고서 재생성 건너뜀 (먼저 frontend에서 npm install)")
        return
    try:
        prod = run_npm_tool(production=True)
        everything = run_npm_tool(production=False)
    except (RuntimeError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        warn(f"npm 보고서 재생성 실패, 기존 파일로 검사: {e}")
        # 고지 파일은 네트워크 없이 node_modules만으로 만들 수 있으므로 기존 목록으로 다시 만든다
        if (OUT / "npm-production.json").exists():
            write_notices(read_json(OUT / "npm-production.json"))
            print("frontend-third-party-notices.txt 갱신(기존 npm-production.json 기준)")
        return
    write_json(OUT / "npm-production.json", prod)
    write_json(OUT / "npm-all.json", everything)
    write_notices(prod)
    print(f"npm-production.json({len(prod)}개), npm-all.json({len(everything)}개), "
          "frontend-third-party-notices.txt 갱신")


def split_key(key: str) -> tuple[str, str]:
    name, _, version = key.rpartition("@")
    return name, version


def npm_rows() -> list[dict]:
    prod = read_json(OUT / "npm-production.json")
    everything = read_json(OUT / "npm-all.json")
    direct = {}
    pkg = read_json(FRONTEND / "package.json")
    for n in pkg.get("dependencies", {}):
        direct[n] = True
    for n in pkg.get("devDependencies", {}):
        direct[n] = True

    rows, seen = [], set()
    for key, info in everything.items():
        name, version = split_key(key)
        lic = info.get("licenses", "UNKNOWN")
        if isinstance(lic, list):  # 여러 라이선스가 나열되면 모두 지켜야 하는 것으로 본다
            lic = " AND ".join(lic)
        rows.append({"eco": "npm", "scope": "runtime" if key in prod else "dev", "name": name,
                     "version": version, "license": lic, "basis": NPM_LICENSE_TOOL,
                     "direct": name in direct, "via": ""})
        seen.add(key)

    # 이 OS에 설치되지 않은 플랫폼별 바이너리(optional)도 package-lock.json의 license 필드로 확인
    lock = FRONTEND / "package-lock.json"
    if lock.exists():
        packages = read_json(lock).get("packages", {})
        for path, info in packages.items():
            if not path:
                continue
            name = path.rsplit("node_modules/", 1)[-1]
            if info.get("link") and info.get("resolved") in packages:
                # 11/26: 다른 패키지 자리를 채우는 저장소 안 빈 패키지(frontend/vendor-stubs, LICENSES.md 2.6).
                # 링크는 버전·라이선스가 없으므로 가리키는 패키지의 것을 쓰고 이름에 무엇으로 바꿨는지 적는다
                target = packages[info["resolved"]]
                rows.append({"eco": "npm", "scope": "runtime", "name": f"{name} → {target.get('name', '?')}",
                             "version": target.get("version", "?"), "license": target.get("license", "UNKNOWN"),
                             "basis": f"package-lock.json 링크({info['resolved']})", "direct": False, "via": ""})
                seen.add(f"{name}@{target.get('version')}")
                continue
            key = f"{name}@{info.get('version')}"
            if key in seen:
                continue
            seen.add(key)
            scope = "dev" if (info.get("dev") or info.get("devOptional")) else "runtime"
            rows.append({"eco": "npm", "scope": scope, "name": name, "version": info.get("version", "?"),
                         "license": info.get("license", "UNKNOWN"),
                         "basis": "package-lock.json (이 OS에 미설치)", "direct": name in direct, "via": ""})
    return rows


# ---------------------------------------------------------------------------
# 검사·출력
# ---------------------------------------------------------------------------
def evaluate(rows: list[dict]) -> list[dict]:
    for r in rows:
        r["category"] = classify(r["license"])
        r["reviewed"] = reviewed_note(r["name"], r["license"])
        bad_runtime = r["scope"] == "runtime" and (
            r["category"] in ("strong", "unknown")
            or (r["category"] in ("weak", "data") and not r["reviewed"])
        )
        r["fail"] = bad_runtime
    return rows


def print_table(rows: list[dict]) -> None:
    header = ("ECO", "SCOPE", "PACKAGE", "VERSION", "LICENSE", "CATEGORY", "STATUS")
    lines = []
    for r in rows:
        if r["fail"]:
            status = "FAIL"
        elif r["reviewed"]:
            status = "검토됨: " + r["reviewed"]
        elif r["category"] in ("strong", "unknown"):
            status = "개발 전용이지만 확인 필요"
        else:
            status = "미검토 (개발 전용)"
        name = r["name"] + (" (직접)" if r["direct"] else "")
        lines.append((r["eco"], r["scope"], name, r["version"], r["license"], r["category"], status))
    widths = [max(len(str(x[i])) for x in [header, *lines]) for i in range(6)]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths) + "  {}"
    print(fmt.format(*header))
    print(fmt.format(*["-" * w for w in widths], "-" * 6))
    for line in lines:
        print(fmt.format(*line))


def main() -> int:
    # Git Bash(mintty)는 UTF-8을 기대하지만 파이썬은 파이프로 보고 cp949로 출력해 한글이 깨진다
    if hasattr(sys.stdout, "reconfigure"):
        if os.environ.get("MSYSTEM") and not os.environ.get("PYTHONIOENCODING"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        else:
            sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="라이선스 허용목록 검사")
    parser.add_argument("--offline", action="store_true",
                        help="보고서를 다시 만들지 않고 docs/licenses/*.json만 읽어 검사")
    args = parser.parse_args()

    # backend venv가 아니면 venv의 python으로 다시 실행 (설치된 패키지를 그 venv에서 읽어야 하므로)
    vpy = venv_python()
    if not in_backend_venv() and vpy is not None:
        return subprocess.call([str(vpy), str(Path(__file__).resolve()), *sys.argv[1:]])

    try:
        if not args.offline:
            regen_python()
            regen_npm()
        rows = evaluate(python_rows() + npm_rows())
    except (OSError, RuntimeError, json.JSONDecodeError, KeyError) as e:
        print(f"[오류] 보고서 생성/읽기 실패: {e}")
        return 2

    # 요약
    print()
    print("요약 (생태계/범위별 분류 개수)")
    summary: dict = {}
    for r in rows:
        k = (r["eco"], r["scope"])
        summary.setdefault(k, {}).setdefault(r["category"], 0)
        summary[k][r["category"]] += 1
    for (eco, scope), cats in sorted(summary.items()):
        detail = ", ".join(f"{CATEGORY_KO[c]} {n}" for c, n in sorted(cats.items(), key=lambda x: CATEGORY_ORDER.index(x[0])))
        print(f"  {eco:<6} {scope:<8} 합계 {sum(cats.values()):>3}  ({detail})")

    # 허용 목록 밖
    flagged = [r for r in rows if r["category"] != "permissive"]
    print()
    if flagged:
        print(f"허용 목록 밖 {len(flagged)}건")
        print_table(sorted(flagged, key=lambda r: (not r["fail"], r["eco"], r["scope"], r["name"])))
    else:
        print("허용 목록 밖 항목 없음")

    clarified = [r for r in rows if r["basis"].startswith("확인:")]
    if clarified:
        print()
        print("메타데이터가 모호해 라이선스 파일로 확정한 항목")
        for r in clarified:
            print(f"  {r['name']} {r['version']}: {r['license']} - {r['basis'][4:]}")

    failed = [r for r in rows if r["fail"]]
    print()
    if failed:
        print(f"결과: 실패 - 런타임 의존성 {len(failed)}건이 정책 위반 (LICENSES.md 1절 참고)")
        return 1
    print("결과: 통과 - 런타임 의존성에 강한 카피레프트·미확인·미검토 라이선스 없음")
    return 0


if __name__ == "__main__":
    sys.exit(main())
