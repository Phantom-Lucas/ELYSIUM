"""Generate the complete endpoint/field reference from the exported OpenAPI."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
schema = json.loads((ROOT / "docs/openapi.json").read_text(encoding="utf-8"))
lines = [
    "# ELYSIUM 接口字段参考", "",
    "由 `scripts/export_api_reference.py` 从 `docs/openapi.json` 生成。调用流程与实现状态见 [接口文档](接口文档.md)。", "",
    "表中的必填指请求或模型字段是否必须出现，不代表非空。成功结构为任意对象的旧接口，业务返回字段另见中文主文档；预留画像和任务响应已经声明具体模型。", "",
    "## HTTP 接口", "",
]


def clean(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def kind(value):
    if "$ref" in value:
        return value["$ref"].rsplit("/", 1)[-1]
    if "anyOf" in value:
        return " / ".join(kind(part) for part in value["anyOf"])
    if "enum" in value:
        return " / ".join(json.dumps(part, ensure_ascii=False) for part in value["enum"])
    if value.get("type") == "array":
        return "array<" + kind(value.get("items", {})) + ">"
    name = value.get("type", "any")
    return name + (" (" + value["format"] + ")" if "format" in value else "")


def limits(value):
    names = {
        "minLength": "最短", "maxLength": "最长", "minimum": "最小", "maximum": "最大",
        "exclusiveMinimum": "大于", "exclusiveMaximum": "小于", "minItems": "最少项", "maxItems": "最多项",
        "pattern": "格式",
    }
    result = [label + " " + str(value[key]) for key, label in names.items() if key in value]
    if "default" in value:
        result.append("默认 " + json.dumps(value["default"], ensure_ascii=False))
    if "description" in value:
        result.append(value["description"])
    if "anyOf" in value:
        result.extend(limits(part) for part in value["anyOf"] if limits(part))
    return "；".join(result) or "—"


count = 0
for path, operations in schema["paths"].items():
    for method, operation in operations.items():
        if method not in {"get", "post", "patch", "delete", "put", "head", "options"}:
            continue
        count += 1
        lines += [f"### {method.upper()} {path}", "", "分组：" + "、".join(operation.get("tags", [])), ""]
        security = operation.get("security", [])
        lines += ["鉴权：" + ("、".join(security[0]) if security else "无需登录") + "。", ""]
        parameters = operation.get("parameters", [])
        if parameters:
            lines += ["| 字段 | 位置 | 必填 | 类型 | 约束 |", "| --- | --- | --- | --- | --- |"]
            for parameter in parameters:
                value = parameter.get("schema", {})
                cells = [parameter["name"], parameter["in"], "是" if parameter.get("required") else "否", kind(value), limits(value)]
                lines.append("| " + " | ".join(clean(cell) for cell in cells) + " |")
            lines.append("")
        body = operation.get("requestBody")
        if body:
            for mime, content in body["content"].items():
                lines += [f"正文：`{mime}`，{'必填' if body.get('required') else '可选'}，模型 `{kind(content.get('schema', {}))}`。", ""]
        else:
            lines += ["无声明的请求正文。Steam 回调的 OpenID 参数另由回调验证器读取，见主文档。" if path.endswith("/callback") else "无请求正文。", ""]
        lines += ["| 成功状态 | 内容类型 | 模型或说明 |", "| --- | --- | --- |"]
        for code, response in operation.get("responses", {}).items():
            if not code.startswith(("2", "3")):
                continue
            contents = response.get("content", {})
            if not contents:
                lines.append(f"| {code} | — | 无正文 |")
            for mime, content in contents.items():
                lines.append(f"| {code} | {mime} | {clean(kind(content.get('schema', {})))} |")
        lines += ["", "通用业务错误使用 `ErrorResponse`；具体错误条件见主文档。", ""]

lines += ["## 数据模型", ""]
for name, model in schema.get("components", {}).get("schemas", {}).items():
    lines += [f"### {name}", "", "| 字段 | 必填 | 类型 | 约束 |", "| --- | --- | --- | --- |"]
    for field, value in model.get("properties", {}).items():
        cells = [field, "是" if field in model.get("required", []) else "否", kind(value), limits(value)]
        lines.append("| " + " | ".join(clean(cell) for cell in cells) + " |")
    if model.get("additionalProperties") is False:
        lines += ["", "不接受未声明的额外字段。"]
    lines.append("")

(ROOT / "docs/接口字段参考.md").write_text("\n".join(lines), encoding="utf-8")
print(f"Generated {count} endpoint definitions and {len(schema['components']['schemas'])} models.")
