#!/usr/bin/env python3
"""不可信輸入的 schema 守門(零依賴,stdlib only)。

抽自 anthropics/financial-services 的 scripts/validate.py + subagent output_schema
機制,但去掉 jsonschema 外部依賴,只實作它們實際用到的子集,並補上安全預設。

核心用途:一個「讀不可信文件的 reader」worker,唯一輸出通道是結構化 JSON;
把它的輸出過這道守門再交給下游有工具/會寫檔的 orchestrator——夾帶在文件裡的
惡意指令無法以自由文字存活,只能塞進被長度+字元類限制的 schema 欄位。

支援的 schema 關鍵字(刻意小而嚴):
    type(object/array/string/integer/number/boolean/null)、required、
    properties、items、enum、const、
    additionalProperties(**預設 False**,比 JSON Schema 更嚴——沒宣告的鍵一律拒)、
    maxLength/minLength、pattern(整串 fullmatch)、maxItems/minItems、
    maximum/minimum。

回傳 (ok: bool, errors: list[str])。設計成「白名單 + 預設拒絕」:
- object 預設 additionalProperties=False(官方也這樣用),防止注入額外欄位。
- string 沒給 maxLength 時套用 default_max_len(預設 512),防止超長 payload。
- pattern 用 re.fullmatch,且對整串限制;沒 pattern 的字串至少受 maxLength 保護。
"""

import re
from typing import Any

_TYPES = {
    "object": dict, "array": list, "string": str,
    "integer": int, "number": (int, float), "boolean": bool, "null": type(None),
}


def validate(instance: Any, schema: dict, *, default_max_len: int = 512):
    errors: list[str] = []
    _walk(instance, schema, "", errors, default_max_len)
    return (len(errors) == 0, errors)


def _walk(inst, schema, path, errors, dml):
    p = path or "<root>"

    # type
    t = schema.get("type")
    if t is not None:
        py = _TYPES.get(t)
        # bool 是 int 子類:integer/number 不該接受 True/False
        if t in ("integer", "number") and isinstance(inst, bool):
            errors.append(f"{p}: expected {t}, got boolean")
            return
        if py is not None and not isinstance(inst, py):
            errors.append(f"{p}: expected {t}, got {type(inst).__name__}")
            return

    if "const" in schema and inst != schema["const"]:
        errors.append(f"{p}: expected const {schema['const']!r}")
    if "enum" in schema and inst not in schema["enum"]:
        errors.append(f"{p}: {inst!r} not in enum")

    if isinstance(inst, str):
        _check_str(inst, schema, p, errors, dml)
    elif isinstance(inst, (int, float)) and not isinstance(inst, bool):
        _check_num(inst, schema, p, errors)
    elif isinstance(inst, dict):
        _check_obj(inst, schema, p, errors, dml)
    elif isinstance(inst, list):
        _check_arr(inst, schema, p, errors, dml)


def _check_str(inst, schema, p, errors, dml):
    ml = schema.get("maxLength", dml)  # 安全預設:沒宣告也套上限
    if len(inst) > ml:
        errors.append(f"{p}: string length {len(inst)} > maxLength {ml}")
    if "minLength" in schema and len(inst) < schema["minLength"]:
        errors.append(f"{p}: string length {len(inst)} < minLength {schema['minLength']}")
    pat = schema.get("pattern")
    if pat is not None and re.fullmatch(pat, inst) is None:
        errors.append(f"{p}: does not match pattern {pat!r}")


def _check_num(inst, schema, p, errors):
    if "maximum" in schema and inst > schema["maximum"]:
        errors.append(f"{p}: {inst} > maximum {schema['maximum']}")
    if "minimum" in schema and inst < schema["minimum"]:
        errors.append(f"{p}: {inst} < minimum {schema['minimum']}")


def _check_obj(inst, schema, p, errors, dml):
    props = schema.get("properties", {})
    for req in schema.get("required", []):
        if req not in inst:
            errors.append(f"{p}: missing required key '{req}'")
    # additionalProperties 預設 False(比標準 JSON Schema 嚴,是刻意的安全預設)
    allow_extra = schema.get("additionalProperties", False)
    for k, v in inst.items():
        if k in props:
            _walk(v, props[k], f"{p}.{k}", errors, dml)
        elif allow_extra is True:
            continue
        elif isinstance(allow_extra, dict):
            _walk(v, allow_extra, f"{p}.{k}", errors, dml)
        else:
            errors.append(f"{p}: additional key '{k}' not allowed")


def _check_arr(inst, schema, p, errors, dml):
    if "maxItems" in schema and len(inst) > schema["maxItems"]:
        errors.append(f"{p}: {len(inst)} items > maxItems {schema['maxItems']}")
    if "minItems" in schema and len(inst) < schema["minItems"]:
        errors.append(f"{p}: {len(inst)} items < minItems {schema['minItems']}")
    item_schema = schema.get("items")
    if item_schema:
        for i, v in enumerate(inst):
            _walk(v, item_schema, f"{p}[{i}]", errors, dml)


if __name__ == "__main__":
    import json
    import sys
    if len(sys.argv) != 3:
        sys.exit("usage: schema_guard.py <instance.json> <schema.json>")
    inst = json.loads(open(sys.argv[1]).read())
    sch = json.loads(open(sys.argv[2]).read())
    ok, errs = validate(inst, sch)
    if ok:
        print("OK")
    else:
        print("INVALID:")
        for e in errs:
            print(" ", e)
    sys.exit(0 if ok else 1)
