import type { Capabilities, GameMetadataStatus, SourcedGameMetadata } from "../api/client";
import type { ReferenceView } from "./view.js";

export interface ImageNotice { gameId: string; text: string; error: boolean }

export function renderGameMetadata(root: HTMLElement, view: ReferenceView, status: GameMetadataStatus | null, busy: boolean) {
  if (view.state.page === "library") {
    const tools = root.querySelector(".el-tools");
    if (!tools) return;
    let button = tools.querySelector<HTMLButtonElement>('[data-action="refresh-game-metadata"]');
    if (!button) {
      button = document.createElement("button");
      button.type = "button";
      button.className = "el-quiet cursor-interaction";
      button.dataset.action = "refresh-game-metadata";
      button.dataset.extension = "game-metadata";
      tools.append(button);
    }
    const active = (status?.queued ?? 0) + (status?.running ?? 0);
    button.textContent = active ? "正在完善游戏信息" : "完善游戏信息";
    button.disabled = busy || !!active || status?.total === 0;
    let note = root.querySelector<HTMLElement>('[data-extension="game-metadata-status"]');
    if (!status?.total) {
      note?.remove();
      return;
    }
    if (!note) {
      note = document.createElement("p");
      note.dataset.extension = "game-metadata-status";
      note.className = "el-small el-muted";
      note.setAttribute("role", "status");
      tools.after(note);
    }
    const missing = status.partial + status.failed + status.missing;
    const message = active ? `待处理 ${active} 款，已完善 ${status.ready} 款`
      : `已完善 ${status.ready} 款${missing ? `，资料待补 ${missing} 款` : ""}`;
    const hint = !active && missing && status.ai_fallback_available ? "。商店资料缺失时，AI 可根据公开来源补充。" : "";
    if (note.textContent !== message + hint) note.textContent = message + hint;
    return;
  }
  if (view.state.page !== "detail") return;
  const game = view.game(view.state.game)?.raw;
  const metadata = game?.store_metadata;
  const form = root.querySelector('form[data-form="game-facts"]');
  if (!metadata || !form) return;
  const input = form.querySelector<HTMLInputElement>('input[name="tags"]');
  if (input && !input.dataset.metadataTags) {
    input.dataset.metadataTags = "true";
    const tags = game?.facts?.find((fact) => fact.type === "user_tags")?.value
      ?? game?.facts?.find((fact) => fact.type === "tags")?.value;
    input.value = typeof tags === "string" ? tags : "";
    input.required = false;
    input.placeholder = "补充自己的标签";
  }
  const section = document.createElement("section");
  section.className = "el-section el-stack";
  section.dataset.extension = "store-metadata";
  const heading = document.createElement("h3");
  heading.textContent = "游戏简介与标签";
  section.append(heading);
  const add = (label: string, value: string, source: Pick<SourcedGameMetadata<unknown>, "source" | "url">) => {
    const line = document.createElement("p");
    line.textContent = label ? `${label} · ${value} ` : `${value} `;
    if (URL.canParse(source.url) && ["https:", "http:"].includes(new URL(source.url).protocol)) {
      const link = document.createElement("a");
      link.className = "el-small";
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = { steam_store: "Steam 商店", steamspy: "SteamSpy", inference: "AI 整理 · 查看来源" }[source.source];
      line.append(link);
    }
    section.append(line);
  };
  if (metadata.description) add("", metadata.description.value, metadata.description);
  if (metadata.genres?.length) add("游戏类型", metadata.genres.join("、"), { source: "steam_store", url: metadata.url });
  if (metadata.tags?.value.length) add("玩法标签", metadata.tags.value.join("、"), metadata.tags);
  const previous = root.querySelector('[data-extension="store-metadata"]');
  if (section.children.length > 1) {
    if (previous) previous.replaceWith(section);
    else form.before(section);
  }
}

export function enhanceLibraryVisibility(root: HTMLElement, view: ReferenceView, showHidden: boolean, busy: boolean) {
  if (view.state.page === "library") {
    const tools = root.querySelector(".el-tools");
    if (tools && !tools.querySelector('[data-extension="library-visibility"]')) {
      const label = document.createElement("label");
      label.className = "el-row el-small";
      label.dataset.extension = "library-visibility";
      label.innerHTML = '<input type="checkbox" data-change="show-hidden">显示隐藏游戏';
      tools.append(label);
    }
    const input = root.querySelector<HTMLInputElement>('[data-change="show-hidden"]');
    if (input) { input.checked = showHidden; input.disabled = busy; }
  }
  if (view.state.page !== "detail") return;
  const game = view.game(view.state.game);
  const hero = root.querySelector(".el-detail-hero");
  if (!game?.raw || !hero) return;
  let controls = hero.querySelector<HTMLElement>('[data-extension="game-visibility"]');
  if (!controls) {
    controls = document.createElement("div");
    controls.className = "el-actions";
    controls.dataset.extension = "game-visibility";
    controls.innerHTML = '<button type="button" class="el-quiet cursor-interaction" data-action="toggle-game-hidden"></button><span class="el-note"></span>';
    hero.lastElementChild?.append(controls);
  }
  const button = controls.querySelector("button")!;
  button.textContent = game.raw.hidden ? "取消隐藏" : "隐藏游戏";
  button.disabled = busy;
  controls.querySelector("span")!.textContent = game.raw.hidden
    ? "此游戏已隐藏，可在游戏库勾选“显示隐藏游戏”后找回。"
    : "隐藏后默认不显示在游戏库，也不参与库内推荐；游戏资料会保留。";
}

/** Requested additions use the reference's existing layout and visual classes. */
export function enhanceLibraryUI(root: HTMLElement, view: ReferenceView, capabilities: Capabilities | null, imageBusy: boolean, imageNotice: ImageNotice | null = null) {
  root.querySelector(".el-footer")?.remove();
  const unavailable = capabilities?.modules.personal_info.available === false;
  const personalPage = ["detail", "profile"].includes(view.state.page);
  const agent = view.state.page === "recommend" ? "recommendation" : view.state.page === "guide" ? "guide" : null;
  const hintText = personalPage && unavailable
    ? "画像管理为预留模块：个人记录、编辑、锁定、移除及审核暂不可保存。示例条目仅供展示；游戏资料、图片和出库可以正常保存。"
    : agent && capabilities?.modules[agent].available === false
      ? capabilities.library_analysis
        ? `${agent === "guide" ? "攻略" : "推荐"}需要后端配置模型和 Tavily 搜索。`
        : `${agent === "guide" ? "攻略" : "推荐"} Agent 为预留模块，尚未接入。聊天管理可用，暂不能生成回答。`
      : "";
  if (hintText && !root.querySelector('[data-extension="module-status"]')) {
    const hint = document.createElement("p");
    hint.className = "el-note";
    hint.dataset.extension = "module-status";
    hint.textContent = hintText;
    root.querySelector(".el-main")?.prepend(hint);
  }
  if (unavailable) {
    for (const button of root.querySelectorAll<HTMLElement>('[data-action="add-item"], [data-action="edit-item"], [data-action="lock-item"], [data-action="remove-item"], [data-action="accept"], [data-action="reject"], [data-action="undo"]')) {
      button.title = "画像模块仅预留接口，尚未接入，操作暂不能保存";
      button.dataset.reserved = "personal-info";
    }
  }
  if (view.state.page !== "detail") return;
  const game = view.game(view.state.game);
  if (!game?.raw) return;
  const hero = root.querySelector<HTMLElement>(".el-detail-hero");
  const background = game.raw.facts?.find((fact) => fact.type === "user_background_image")?.value;
  if (hero) {
    if (typeof background === "string" && background.startsWith("data:image/")) {
      hero.style.backgroundImage = `linear-gradient(90deg, rgba(27,40,56,.94), rgba(27,40,56,.76)), url("${background}")`;
      hero.style.backgroundSize = "cover";
      hero.style.backgroundPosition = "center";
      hero.dataset.customBackground = "true";
    } else if (hero.dataset.customBackground) {
      hero.style.removeProperty("background-image");
      hero.style.removeProperty("background-size");
      hero.style.removeProperty("background-position");
      delete hero.dataset.customBackground;
    }
    if (!hero.querySelector('[data-action="delete-game"]')) {
      const button = document.createElement("button");
      button.className = "el-quiet cursor-interaction";
      button.dataset.action = "delete-game";
      button.dataset.extension = "delete-game";
      button.textContent = "游戏出库";
      hero.lastElementChild?.append(button);
    }
  }
  const facts = root.querySelector('form[data-form="game-facts"]');
  if (facts && !root.querySelector('[data-extension="game-image"]')) {
    const section = document.createElement("section");
    section.className = "el-section";
    section.dataset.extension = "game-image";
    section.innerHTML = `<h3>游戏图片</h3><label>上传封面与背景图<input type="file" data-change="game-image" accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"></label><p class="el-note">支持 PNG、JPEG、WebP，最大 5 MiB。选择文件后，点击“上传图片”保存为游戏封面和详情背景。</p><div class="el-actions"><button type="button" class="el-primary cursor-interaction" data-action="upload-game-image">上传图片</button><button type="button" class="el-quiet cursor-interaction" data-action="clear-game-image">恢复默认图片</button><span class="el-muted el-small" data-image-status aria-live="polite"></span></div><p class="el-note" data-image-message hidden></p>`;
    facts.parentElement!.append(section);
  }
  const file = root.querySelector<HTMLInputElement>('[data-change="game-image"]');
  if (file) file.disabled = imageBusy;
  const upload = root.querySelector<HTMLButtonElement>('[data-action="upload-game-image"]');
  if (upload) { upload.disabled = imageBusy; upload.textContent = imageBusy ? "上传中…" : "上传图片"; }
  const clear = root.querySelector<HTMLButtonElement>('[data-action="clear-game-image"]');
  if (clear) clear.disabled = imageBusy || !background;
  const status = root.querySelector("[data-image-status]");
  if (status) status.textContent = imageBusy ? "正在读取并保存图片…" : background ? "已保存自定义图片" : "正在使用默认图片";
  const message = root.querySelector<HTMLElement>("[data-image-message]");
  const notice = imageNotice?.gameId === game.id ? imageNotice : null;
  if (message) {
    message.hidden = !notice;
    message.textContent = notice?.text || "";
    message.setAttribute("role", notice?.error ? "alert" : "status");
  }
}

export async function readGameImage(file: File): Promise<string> {
  if (file.size > 5242880) throw new Error("图片不能超过 5 MiB，请压缩后重新选择。");
  if (!file.size) throw new Error("图片文件为空，请重新选择。");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    let settled = false;
    const finish = (error: Error | null, result?: string) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (error) reject(error);
      else resolve(result!);
    };
    const timer = setTimeout(() => {
      finish(new Error("图片读取超时，请重新选择文件后重试。"));
      reader.abort();
    }, 15000);
    reader.onload = () => {
      const encoded = String(reader.result).split(",")[1] || "";
      let header: string;
      try { header = atob(encoded.slice(0, 24)); }
      catch { finish(new Error("图片文件无法读取，请重新选择。")); return; }
      // Windows may supply an empty or generic MIME type. Trust the file header,
      // and send the canonical MIME expected by the server, not OS metadata.
      const mime = header.startsWith("\x89PNG\r\n\x1a\n") ? "image/png"
        : header.startsWith("\xff\xd8\xff") ? "image/jpeg"
        : header.startsWith("RIFF") && header.slice(8, 12) === "WEBP" ? "image/webp" : null;
      if (!mime) { finish(new Error("请选择 PNG、JPEG 或 WebP 图片。")); return; }
      finish(null, `data:${mime};base64,${encoded}`);
    };
    reader.onerror = () => finish(new Error("无法读取图片，请重新选择。"));
    reader.onabort = () => finish(new Error("图片读取已取消，请重新选择。"));
    try { reader.readAsDataURL(file); }
    catch { finish(new Error("无法读取图片，请重新选择。")); }
  });
}
