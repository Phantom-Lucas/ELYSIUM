export const overallProfileFields = ["玩法偏好", "单次游玩时长", "攻略帮助偏好", "游玩频率"];
export const gameProfileFields = ["游玩状态", "当前进度", "当前目标", "游玩环境", "本作玩法倾向"];
export const freeProfileCategory = "自由条目";

const legacyFields: Record<string, [category: string, part?: string]> = {
  游玩习惯: ["单次游玩时长"],
  当前章节: ["当前进度", "chapter"],
  游戏版本: ["游玩环境", "version"],
  游戏模式: ["游玩环境", "mode"],
  玩法倾向: ["本作玩法倾向"],
};

export const guideDepthLabels = { hint: "给个方向", detailed: "具体步骤", solution: "直接解答" };
export const guideSpoilerLabels = {
  current_progress: "当前进度以内",
  current_game: "仅讨论本题，不涉及后续",
  unrestricted: "本题允许涉及后续",
};

type Part = { key: string; label: string; choices?: Record<string, string>; multiline?: boolean };
const fields: Record<string, Part[]> = {
  当前进度: [{ key: "chapter", label: "章节或区域" }, { key: "milestone", label: "当前进展", multiline: true }],
  游玩环境: [
    { key: "version", label: "游戏版本" }, { key: "difficulty", label: "难度" },
    { key: "mode", label: "游戏模式" }, { key: "mods", label: "模组" },
  ],
  攻略帮助偏好: [
    { key: "help_depth", label: "默认帮助程度", choices: guideDepthLabels },
    { key: "spoiler_scope", label: "默认剧透范围", choices: guideSpoilerLabels },
  ],
};

export function canonicalProfileCategory(category: string) {
  return legacyFields[category]?.[0] || category;
}

export function profileParts(category: string, value: unknown): Record<string, string> {
  if (typeof value === "string") {
    const key = legacyFields[category]?.[1] || (category === "当前进度" ? "milestone" : undefined);
    return key && value.trim() ? { [key]: value.trim() } : {};
  }
  if (!value || typeof value !== "object") return {};
  const record = value as Record<string, unknown>;
  return Object.fromEntries((fields[category] || []).flatMap(({ key }) =>
    typeof record[key] === "string" ? [[key, record[key]]] : [],
  ));
}

export function formatProfileParts(category: string, value: unknown) {
  const parts = profileParts(category, value);
  return (fields[canonicalProfileCategory(category)] || []).flatMap(({ key, label, choices }) => {
    const text = parts[key];
    if (!text) return [];
    return [key === "milestone" ? text : `${label}：${choices?.[text] ?? text}`];
  }).join(" · ");
}

export function profileFormValue(data: FormData, category: string, name = "text") {
  const parts = fields[category];
  if (!parts) return String(data.get(name) || "").trim();
  const values = Object.fromEntries(parts.flatMap(({ key }) => {
    const value = String(data.get(`${name}.${key}`) || "").trim();
    return value ? [[key, value]] : [];
  }));
  return category === "当前进度" && !values.chapter ? values.milestone || "" : values;
}

export function profileFieldInputs(category: string, storedCategory: string, value: unknown, name = "text") {
  const parts = fields[category];
  if (!parts) return undefined;
  const values = profileParts(storedCategory, value);
  const box = document.createElement("div");
  box.className = "el-stack";
  for (const { key, label, choices, multiline } of parts) {
    const field = document.createElement("label");
    field.textContent = label;
    let input;
    if (choices) {
      input = document.createElement("select");
      input.add(new Option("未设置", ""));
      for (const [option, text] of Object.entries(choices)) input.add(new Option(text, option));
    } else {
      input = multiline ? document.createElement("textarea") : document.createElement("input");
      input.maxLength = 300;
    }
    input.name = `${name}.${key}`;
    input.value = values[key] || "";
    field.append(input);
    box.append(field);
  }
  return box;
}
