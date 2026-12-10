import { api, ApiError, post, patch } from "../api/client";
import type {
  Capabilities,
  Chat,
  Game,
  GameMetadataStatus,
  ImportJob,
  LibraryPage,
  Message,
  SteamState,
  SteamPreview,
  Task,
  User,
} from "../api/client";
import type { AgentResult } from "../api/contracts";
import { errorText } from "../utils";
import { createReferenceView } from "./view.js";
import type { ViewChat, ViewGame } from "./view.js";
import fixtures from "./games.json";
import { personalInfoClient } from "./personal-info";
import { freeProfileCategory, guideDepthLabels, guideSpoilerLabels, profileFormValue, profileParts } from "./profile-fields";
import { enhanceLibraryUI, enhanceLibraryVisibility, readGameImage, renderGameMetadata } from "./library-ui";
import { createPrivacyUI } from "./privacy-ui";
import { enhancePersonalRecords, renderConversationPersonalInfo } from "./personal-record-ui";
import type { ImageNotice } from "./library-ui";
import { enhanceSteamUI } from "./steam-ui";
import type { SteamKeyNotice } from "./steam-ui";
import { enhanceSteamSelection, filteredSteamGames, newSteamSelection } from "./steam-selection";
import {
  renderLibraryAnalysis, renderRecommendationChat, renderRecommendationProgress,
} from "./recommendation-ui";
import type { LibraryAnalysis } from "./recommendation-ui";
import { renderGuideChat, renderGuideProgress } from "./guide-ui";

function steamCover(appId: string | number) {
  return `https://cdn.akamai.steamstatic.com/steam/apps/${appId}/library_600x900.jpg`;
}

/** Original HTML presentation, with service calls kept outside the templates. */
export function mountReferenceApp(root: HTMLElement) {
  const failedCoverUrls = new Set<string>();
  const view = createReferenceView(root, failedCoverUrls);
  const recommendationPanels = [".el-chat-title > details", ".el-condition-grid + details"];
  const openRecommendationPanels = new WeakMap<ViewChat, string[]>();
  let renderedRecommendationChat: ViewChat | undefined;
  const sampleProfile = structuredClone({
    records: view.records,
    prefs: view.prefs,
    proposals: view.proposals,
  });
  let user: User | null = null;
  let capabilities: Capabilities | null = null;
  let siteCapabilities: Capabilities | null = null;
  function setSiteCapabilities(value: Capabilities) {
    siteCapabilities = value;
    capabilities = user ? { ...value, mode: user.mode ?? (value.mode === "demo" ? "demo" : "real") } : value;
  }
  let steamState: SteamState | null = null;
  let steamLoading = false;
  let steamKeyNotice: SteamKeyNotice | null = null;
  let steamKeyClearing = false;
  let steamKeyVersion = 0;
  let steamRefreshVersion = 0;
  let steamSelection = newSteamSelection();
  let steamSelectionVersion = 0;
  let steamPreviewRequest: AbortController | null = null;
  function resetSteamSelection() {
    steamPreviewRequest?.abort();
    steamSelectionVersion++;
    steamSelection = newSteamSelection();
  }
  const personal = personalInfoClient(view, () => capabilities?.modules.personal_info.available === true);
  const privacy = createPrivacyUI(root, leaveAccount, fail);
  let libraryShowHidden = false, visibilityPending = false;
  let disposed = false,
    generation = 0;
  let authPending: "login" | "register" | "demo" | null = null;
  let authVersion = 0;
  let renderedAuthTab: string | null = null;
  let searchComposing = false;
  let imageBusy = false;
  let imageNotice: ImageNotice | null = null;
  let selectedImage: { file: File; gameId: string } | null = null;
  let imageRequest: AbortController | null = null;
  const deletePending = new Set<string>();
  const defaultCovers = { ...view.covers };
  const composingFields = new WeakSet<Element>();
  const pendingForms = new Set<string>();
  const pendingButtons = new WeakMap<HTMLButtonElement, { text: string; disabled: boolean }>();
  const streams = new Set<EventSource>();
  const timers = new Set<ReturnType<typeof setTimeout>>();
  let analysisOpen = false;
  let analysis: LibraryAnalysis | null = null;
  let analysisLoading = false;
  let analysisPoll: ReturnType<typeof setTimeout> | undefined;
  let gameMetadata: GameMetadataStatus | null = null;
  let metadataLoading = false;
  let metadataPoll: ReturnType<typeof setTimeout> | undefined;
  let metadataNeedsReload = false;
  let consentPending = false;
  function formKey(form: HTMLFormElement) {
    return JSON.stringify([
      view.state.page,
      view.state.page === "import" ? view.state.importTab : null,
      view.state.page === "detail" ? view.state.game : null,
      view.state.page === "profile" ? view.state.profileTab : null,
      ["recommend", "guide"].includes(view.state.page) ? view.current()?.id : null,
      form.dataset.form, form.dataset.id, form.dataset.target,
    ]);
  }
  function applyPendingForms() {
    if (disposed) return;
    for (const form of root.querySelectorAll<HTMLFormElement>("form[data-form]")) {
      if (form.dataset.form === "auth") continue; // Authentication has its own labels.
      const busy = pendingForms.has(formKey(form));
      if (form.dataset.form === "steam-key") {
        const clear = form.querySelector<HTMLButtonElement>('[data-action="clear-steam-key"]');
        if (clear) clear.disabled = busy || steamKeyClearing;
      }
      if (busy) form.setAttribute("aria-busy", "true");
      else if (form.getAttribute("aria-busy") === "true") form.removeAttribute("aria-busy");
      for (const button of form.querySelectorAll<HTMLButtonElement>('button[type="submit"]')) {
        if (busy) {
          if (!pendingButtons.has(button)) pendingButtons.set(button, { text: button.textContent || "", disabled: button.disabled });
          button.disabled = true;
          button.textContent = form.dataset.form === "manual" ? "添加中…" : "提交中…";
        } else {
          const previous = pendingButtons.get(button);
          if (previous) {
            button.disabled = previous.disabled;
            button.textContent = previous.text;
            pendingButtons.delete(button);
          }
        }
      }
    }
  }
  function renderToast() {
    let toast = root.querySelector<HTMLElement>(":scope > .el-toast");
    if (view.state.toast) {
      if (!toast) {
        toast = document.createElement("div");
        toast.className = "el-toast";
        toast.setAttribute("role", "status");
        root.querySelector(".el-main")!.before(toast);
      }
      toast.textContent = view.state.toast;
    } else toast?.remove();
  }
  function renderLibrary(tools: HTMLElement) {
    // Keep the actual search input connected. Replacing it, even if focus is
    // restored immediately, cancels a native IME composition session.
    const template = document.createElement("template");
    template.innerHTML = view.libraryHTML();
    const nextTools = template.content.querySelector<HTMLElement>(".el-tools")!;
    const heading = tools.querySelector("h2");
    const nextHeading = nextTools.querySelector("h2");
    if (heading && nextHeading) heading.replaceChildren(...nextHeading.childNodes);
    const sort = tools.querySelector<HTMLSelectElement>('[data-change="sort"]');
    if (sort) sort.value = view.state.sort;
    const search = tools.querySelector<HTMLInputElement>('[data-input="search"]');
    if (search && !searchComposing && search.value !== view.state.search)
      search.value = view.state.search;
    nextTools.remove();
    while (tools.nextSibling) tools.nextSibling.remove();
    tools.parentElement!.append(template.content);
    root.querySelectorAll("button").forEach((button) => button.classList.add("cursor-interaction"));
    renderToast();
  }
  function render() {
    if (disposed) return;
    // The native disclosure state belongs to the chat currently on screen.
    if (renderedRecommendationChat) {
      openRecommendationPanels.set(renderedRecommendationChat, recommendationPanels.filter(
        (selector) => root.querySelector<HTMLDetailsElement>(selector)?.open,
      ));
    }
    // Keep the current form's DOM values through a same-page redraw. Passwords
    // remain in this form only; never put them in view state or browser storage.
    const authTab = view.state.page === "login" ? view.state.authTab : null;
    const authForm = root.querySelector<HTMLFormElement>('form[data-form="auth"]');
    const preserveAuth = !!authTab && renderedAuthTab === authTab;
    const authFields = preserveAuth && authForm
      ? [...authForm.querySelectorAll<HTMLInputElement>("input[name]")].map((field) => ({ name: field.name, value: field.value }))
      : [];
    const focused = preserveAuth && authForm?.contains(document.activeElement)
      ? document.activeElement as HTMLInputElement : null;
    const selection = focused ? { name: focused.name, start: focused.selectionStart, end: focused.selectionEnd } : null;
    const libraryTools = view.state.page === "library"
      ? root.querySelector<HTMLElement>(".el-main > .el-tools") : null;
    const manualForm = view.state.page === "import" && view.state.importTab === "manual"
      ? root.querySelector('form[data-form="manual"]') : null;
    const steamKeyForm = view.state.page === "import" && view.state.importTab === "steam"
      ? root.querySelector('form[data-form="steam-key"]') : null;
    const steamSelectionPanel = view.state.page === "import" && view.state.importTab === "steam"
      ? root.querySelector('[data-extension="steam-selection"]') : null;
    if (libraryTools) renderLibrary(libraryTools);
    else if (manualForm || steamKeyForm || steamSelectionPanel) renderToast();
    else {
      searchComposing = false;
      view.render();
      for (const button of root.querySelectorAll<HTMLButtonElement>('.el-sidebar [data-action="switch-chat"]')) {
        button.title = button.dataset.tooltip ?? "";
      }
    }
    renderedRecommendationChat = view.state.page === "recommend" ? view.current() : undefined;
    if (renderedRecommendationChat) {
      for (const selector of openRecommendationPanels.get(renderedRecommendationChat) ?? []) {
        const panel = root.querySelector<HTMLDetailsElement>(selector);
        if (panel) panel.open = true;
      }
    }
    renderedAuthTab = authTab;
    if (authTab) {
      const form = root.querySelector<HTMLFormElement>('form[data-form="auth"]')!;
      for (const field of authFields) {
        const input = form.elements.namedItem(field.name) as HTMLInputElement | null;
        if (input) input.value = field.value;
      }
      if (selection) {
        const input = form.elements.namedItem(selection.name) as HTMLInputElement | null;
        input?.focus({ preventScroll: true });
        if (selection.start != null && selection.end != null)
          input?.setSelectionRange(selection.start, selection.end);
      }
      form.setAttribute("aria-busy", String(!!authPending));
      for (const button of root.querySelectorAll<HTMLButtonElement>(".el-auth button"))
        button.disabled = !!authPending;
      const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
      if (authPending === "login") submit.textContent = "登录中…";
      if (authPending === "register") submit.textContent = "注册中…";
      const username = form.elements.namedItem("username") as HTMLInputElement;
      username.placeholder = "用户名，3～64 个字符";
      username.minLength = 3;
      username.maxLength = 64;
      const password = form.elements.namedItem("password") as HTMLInputElement;
      password.placeholder = "本地账户密码，至少 10 位";
      password.minLength = 10;
      password.maxLength = 128;
      const note = root.querySelector(".el-auth .el-note");
      if (note) note.textContent = "用户名 3～64 个字符，密码 10～128 位。注册后可使用本地账户登录。";
      if (view.state.toast) {
        // shell() displays errors on signed-in pages; auth() has no toast slot.
        const alert = document.createElement("div");
        alert.className = "el-toast";
        alert.setAttribute("role", "alert");
        alert.textContent = view.state.toast;
        form.before(alert);
      }
    }
    enhanceSteamUI(root, capabilities, steamState, steamLoading, steamKeyNotice, steamKeyClearing, view.state.importResult);
    enhanceSteamSelection(root, steamSelection, capabilities?.mode === "demo");
    enhanceLibraryUI(root, view, capabilities, imageBusy, imageNotice);
    if (capabilities?.game_metadata && capabilities.mode === "real")
      renderGameMetadata(root, view, gameMetadata, metadataLoading);
    enhanceLibraryVisibility(root, view, libraryShowHidden, visibilityPending);
    enhancePersonalRecords(root, view, capabilities?.modules.personal_info.available === true);
    privacy.render(user, view.state.page === "profile" && view.state.profileTab === "settings");
    if (user && view.state.page === "library" && capabilities?.library_analysis)
      renderLibraryAnalysis(root, analysisOpen, analysis, analysisLoading, user.settings.ai_context_consent);
    if (user && view.state.page === "recommend" && capabilities?.modules.recommendation.available) {
      const chat = view.current();
      if (chat) renderRecommendationChat(root, chat, user.settings.ai_context_consent);
    }
    if (user && view.state.page === "guide" && capabilities?.modules.guide.available) {
      const chat = view.current();
      if (chat) renderGuideChat(root, chat, user.settings.ai_context_consent);
    }
    if (capabilities?.modules.personal_info.available && (
      view.state.page === "recommend" && capabilities.modules.recommendation.available
      || view.state.page === "guide" && capabilities.modules.guide.available
    )) {
      const chat = view.current();
      if (chat) renderConversationPersonalInfo(root, chat);
    }
    applyPendingForms();
  }
  function notify(message: string) {
    view.state.toast = message;
    render();
  }
  async function refreshSteam() {
    const owner = user?.id;
    const keyVersion = steamKeyVersion;
    const refreshVersion = ++steamRefreshVersion;
    steamLoading = true;
    render();
    try {
      const result = await api<SteamState>("/integrations/steam");
      if (!disposed && user?.id === owner && refreshVersion === steamRefreshVersion) steamState = keyVersion === steamKeyVersion ? result : {
        ...result, api_key_configured: steamState?.api_key_configured,
        api_key_source: steamState?.api_key_source, api_key_updated_at: steamState?.api_key_updated_at,
      };
    } finally {
      if (refreshVersion === steamRefreshVersion) {
        steamLoading = false;
        render();
      }
    }
  }
  async function authenticate(action: "login" | "register" | "demo", body?: unknown) {
    if (authPending) return;
    authVersion++;
    authPending = action;
    view.state.toast = "";
    render();
    try {
      await signedIn(await post<User>(`/auth/${action}`, body));
    } finally {
      authPending = null;
      render();
    }
  }
  function fail(error: unknown) {
    if (disposed) return;
    const drafts = [...root.querySelectorAll<HTMLFormElement>('form[data-form="item"], form[data-form="proposal"], form[data-form="manual"], form[data-form="game-facts"]')].map((form) => ({
      type: form.dataset.form,
      id: form.dataset.id,
      fields: [...form.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>("input[name], textarea[name], select[name]")].map((field) => ({ name: field.name, value: field.value })),
    }));
    if (error instanceof ApiError && error.status === 401) {
      user = null;
      if (siteCapabilities) setSiteCapabilities(siteCapabilities);
      view.state.page = "login";
    }
    notify(errorText(error));
    for (const draft of drafts) {
      const form = [...root.querySelectorAll<HTMLFormElement>("form[data-form]")].find((value) => value.dataset.form === draft.type && value.dataset.id === draft.id);
      if (form) for (const field of draft.fields) {
        const input = [...form.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>("[name]")].find((value) => value.name === field.name);
        if (input && input.value !== field.value) {
          input.value = field.value;
          if (input.name === "category") input.dispatchEvent(new Event("change"));
        }
      }
    }
  }
  function navigate(page: string, id?: string) {
    if (page !== "import") steamKeyNotice = null;
    if (page !== "detail" || id && id !== view.state.game) {
      selectedImage = null;
      imageNotice = null;
    }
    view.state.page = page;
    view.state.edit = null;
    view.state.toast = "";
    if (id) view.state.game = id;
    render();
    if (page === "library" && analysisOpen && capabilities?.library_analysis)
      void loadLibraryAnalysis().catch(fail);
    if (page === "library" && capabilities?.game_metadata)
      void loadGameMetadata().catch(fail);
    if (page === "import" && capabilities?.mode === "real") void refreshSteam().catch(fail);
    if (capabilities?.modules.personal_info.available) {
      if (page === "profile") void personal.refresh().then(render).catch(fail);
      if (page === "detail") void personal.loadContext(view.state.game).then(render).catch(fail);
    }
  }
  function modelGame(entry: Game): ViewGame {
    const id = entry.external_id || entry.id;
    const fixture =
      capabilities?.mode === "demo"
        ? fixtures.find((value) => String(value.app_id) === id)
        : undefined;
    const fact = (type: string) =>
      entry.facts?.find((value) => value.type === type)?.value;
    const personalTags = fact("user_tags") ?? fact("tags") ?? fixture?.tags;
    const storeTags = [...(entry.store_metadata?.tags?.value || []), ...(entry.store_metadata?.genres || [])];
    const tags = storeTags.length
      ? [...new Set([...(typeof personalTags === "string" ? personalTags.split(" / ") : []), ...storeTags])].filter(Boolean).join(" / ")
      : personalTags;
    const note = fact("user_note"),
      manualTime = fact("user_playtime_minutes");
    const background = fact("user_background_image");
    if (typeof background === "string" && background) view.covers[id] = background;
    else if (defaultCovers[id]) view.covers[id] = defaultCovers[id];
    else if (entry.platform === "steam") view.covers[id] = steamCover(id);
    else delete view.covers[id];
    return {
      id,
      name: entry.display_name,
      owned: entry.ownership === "owned",
      manual: entry.platform !== "steam",
      hours:
        fixture?.hours === null
          ? null
          : entry.platform_data
            ? entry.platform_data.playtime_minutes / 60
            : typeof manualTime === "number"
              ? manualTime / 60
              : null,
      tags: typeof tags === "string" && tags.trim() ? tags : "待补充",
      note: typeof note === "string" ? note : "",
      last: fixture
        ? 100 - fixtures.indexOf(fixture)
        : entry.created_at
          ? Date.parse(entry.created_at)
          : 0,
      raw: entry,
    };
  }
  async function loadLibrary() {
    if (!user) return;
    const current = ++generation,
      entries: Game[] = [];
    let cursor: string | null = "0";
    do {
      const result: LibraryPage = await api(
        "/library?" +
          new URLSearchParams({
            ownership: "all",
            include_hidden: String(libraryShowHidden),
            sort: "playtime",
            limit: "200",
            cursor,
          }),
      );
      entries.push(...result.items);
      cursor = result.next_cursor;
    } while (cursor && !disposed && current === generation);
    if (disposed || current !== generation) return;
    view.games = [...entries.map(modelGame), ...view.games.filter((game) => game.recommendationOnly)];
    render();
  }
  async function loadQueue() {
    const owner = user?.id;
    const result = await api<{ items?: Array<{ game_ref: string }> }>(
      "/suggested-queue",
    );
    if (!disposed && user?.id === owner)
      view.queue = (result.items || [])
        .map(
          (item) =>
            view.games.find((game) => game.raw?.game_ref === item.game_ref)?.id,
        )
        .filter((id): id is string => !!id);
  }
  async function saveImage(sourceImage: string | File, gameId = view.state.game) {
    const game = view.game(gameId);
    if (!game?.raw || imageBusy) return;
    const owner = user?.id;
    const controller = new AbortController();
    imageRequest = controller;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    let timedOut = false;
    imageBusy = true;
    imageNotice = null;
    view.state.toast = "";
    renderToast();
    enhanceLibraryUI(root, view, capabilities, imageBusy, imageNotice);
    try {
      const image = typeof sourceImage === "string" ? sourceImage : await readGameImage(sourceImage);
      if (disposed || user?.id !== owner) return;
      timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 30000);
      const saved = await api<Game>(`/library/${game.raw.id}`, {
        method: "PATCH",
        signal: controller.signal,
        body: JSON.stringify({ expected_revision: game.raw.revision, background_image: image }),
      });
      if (disposed || user?.id !== owner) return;
      const updated = modelGame(saved);
      view.games = view.games.map((value) => value.id === gameId ? updated : value);
      if (view.state.page === "detail" && view.state.game === gameId) {
        const oldArt = root.querySelector<HTMLElement>(".el-detail-art");
        const source = view.covers[gameId];
        const art = document.createElement(source ? "img" : "div");
        art.className = source ? "el-detail-art" : "el-fallback el-detail-art";
        if (art instanceof HTMLImageElement) { art.src = source; art.alt = updated.name; art.draggable = false; }
        else art.textContent = updated.name;
        oldArt?.replaceWith(art);
        imageNotice = { gameId, text: image ? "游戏图片已保存。" : "已恢复默认图片。", error: false };
        selectedImage = null;
        const input = root.querySelector<HTMLInputElement>('[data-change="game-image"]');
        if (input) input.value = "";
      } else if (view.state.page === "library") render();
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) throw error;
      // Keep the detail form and its unsaved Chinese input intact on upload failure.
      if (!disposed && user?.id === owner && view.state.page === "detail" && view.state.game === gameId) {
        imageNotice = { gameId, text: timedOut ? "图片上传超时，请点击“上传图片”重试。" : errorText(error), error: true };
      }
    } finally {
      imageBusy = false;
      clearTimeout(timeout);
      if (imageRequest === controller) imageRequest = null;
      if (!disposed) enhanceLibraryUI(root, view, capabilities, imageBusy, imageNotice);
    }
  }
  function selectImage(field: HTMLInputElement) {
    const file = field.files?.[0];
    if (!file || imageBusy) return;
    selectedImage = { file, gameId: view.state.game };
    imageNotice = { gameId: view.state.game, text: `已选择：${file.name}。点击“上传图片”保存。`, error: false };
    enhanceLibraryUI(root, view, capabilities, imageBusy, imageNotice);
  }
  async function signedIn(value: User) {
    if (disposed) return;
    user = value;
    libraryShowHidden = false;
    visibilityPending = false;
    if (!siteCapabilities) {
      try { setSiteCapabilities(await capabilitiesRequest); } catch { /* Login can still report a service error. */ }
      if (disposed || user?.id !== value.id) return;
    }
    if (siteCapabilities) setSiteCapabilities(siteCapabilities);
    steamState = null;
    steamRefreshVersion++;
    steamLoading = false;
    steamKeyNotice = null;
    resetSteamSelection();
    personal.reset();
    view.state.username =
      capabilities?.mode === "demo" && value.username === "demo"
        ? "Max"
        : value.username;
    if (capabilities?.mode === "demo" && value.username === "demo" && !capabilities.modules.personal_info.available) {
      const sample = structuredClone(sampleProfile);
      view.records = sample.records;
      view.prefs = sample.prefs;
      view.proposals = sample.proposals;
    } else {
      view.records = {};
      view.prefs = [];
      view.proposals = [];
    }
    view.history = [];
    await loadLibrary();
    await loadQueue();
    if (!disposed) {
      const query = new URLSearchParams(location.search);
      if (query.get("steam") === "linked" || query.get("page") === "import") {
        view.state.importTab = "steam";
        navigate("import");
        if (query.get("steam") === "linked") {
          view.state.importResult = "Steam 账号已关联。点击“导入 Steam 游戏库”读取真实游戏。";
          render();
        }
      } else {
        if (query.get("page") === "settings") view.state.profileTab = "settings";
        navigate(query.get("page") === "settings" ? "profile" : "library");
      }
    }
  }
  function draftChat(type: "rec" | "guide", gameId?: string): ViewChat {
    const chat = view.newChat(type, gameId);
    if (type === "guide" && capabilities?.modules.guide.available) {
      chat.useRecord = false;
      chat.background = "";
      const defaults = Object.assign({}, ...view.prefs.filter((item) => item.category === "攻略帮助偏好")
        .map((item) => profileParts(item.category, item.rawValue))) as Record<string, string>;
      chat.depth = guideDepthLabels[defaults.help_depth as keyof typeof guideDepthLabels] || chat.depth;
      chat.spoiler = guideSpoilerLabels[defaults.spoiler_scope as keyof typeof guideSpoilerLabels] || chat.spoiler;
    }
    return chat;
  }
  function uiChat(value: Chat): ViewChat {
    const cached = view.chats.find((chat) => chat.serverId === value.id);
    if (cached) {
      cached.title = value.title;
      return cached;
    }
    const target = view.games.find(
      (game) => game.raw?.game_ref === value.game_ref,
    );
    return {
      ...draftChat(
        value.kind === "recommendation" ? "rec" : "guide",
        target?.id,
      ),
      id: value.id,
      serverId: value.id,
      title: value.title,
    };
  }
  async function loadChats() {
    const result = await api<{ items: Chat[] }>("/chat-sessions");
    if (!disposed)
      view.chats = [
        ...view.chats.filter((chat) => !chat.serverId),
        ...result.items.filter((chat) => chat.context_available).map(uiChat),
      ];
  }
  async function messages(chat: ViewChat, restore = true) {
    if (!chat.serverId) return;
    const result = await api<{ items: Message[] }>(
      `/chat-sessions/${chat.serverId}/messages`,
    );
    if (disposed) return;
    chat.messages = result.items.map((value) => ({
      role: value.role, text: value.content, requestId: value.request_id,
      personalUpdates: value.personal_updates,
    }));
    if (chat.type === "guide" && capabilities?.modules.guide.available) {
      chat.guideResults = Object.fromEntries(
        Object.entries(chat.guideResults || {}).filter(([id]) => result.items.some((item) => item.request_id === id)),
      );
      if (restore) {
        const replies = result.items.filter((item) => item.role === "assistant" && item.request_id).slice(-3);
        for (const reply of replies) {
          if (chat.guideResults[reply.request_id]) continue;
          try {
            const task = await api<{ result: AgentResult | null }>(`/requests/${reply.request_id}`);
            if (disposed) return;
            if (task.result?.guide) chat.guideResults[reply.request_id] = task.result;
          } catch (error) {
            if (!(error instanceof ApiError && [404, 410].includes(error.status))) throw error;
          }
        }
      }
      return;
    }
    if (chat.type !== "rec" || !capabilities?.modules.recommendation.available) return;
    const replies = result.items.filter((item) => item.role === "assistant" && item.request_id);
    const recommendationResults = chat.recommendationResults ??= {};
    if (restore) {
      const mostRecent = replies.at(-1)?.request_id;
      const restoreScope = !Object.keys(recommendationResults).length;
      for (const reply of replies.slice(-3)) {
        if (recommendationResults[reply.request_id]) continue;
        try {
          const task = await api<{ result: AgentResult | null }>(`/requests/${reply.request_id}`);
          if (disposed) return;
          if (task.result) {
            recommendationResults[reply.request_id] = task.result;
            if (restoreScope && reply.request_id === mostRecent) {
              const scope = task.result.state_patch.scope;
              if (scope === "allow_outside" || scope === "library_only") {
                chat.conditions.scope = scope === "allow_outside" ? "all" : "owned";
              }
            }
          }
        } catch (error) {
          if (!(error instanceof ApiError && [404, 410].includes(error.status))) throw error;
        }
      }
    }
    for (const [index, message] of result.items.entries()) {
      const batch = recommendationResults[message.request_id];
      if (message.role === "assistant" && batch?.candidates.length) resultMessage(chat, batch, index);
    }
  }
  async function createChat(type: "rec" | "guide", gameId?: string) {
    if (type === "guide") await personal.loadContext("profile").catch(() => {});
    const target = view.game(gameId || view.state.game);
    const value = await post<Chat>("/chat-sessions", {
      kind: type === "rec" ? "recommendation" : "guide",
      game_ref: type === "guide" ? target?.raw?.game_ref : null,
    });
    const chat = uiChat(value);
    view.chats.push(chat);
    if (type === "rec") view.activeRec = chat.id;
    else view.activeGuide = chat.id;
    return chat;
  }
  async function openChat(type: "rec" | "guide", gameId?: string) {
    await loadChats();
    const targetId = gameId || view.state.game;
    let chat = [...view.chats]
      .reverse()
      .find(
        (value) =>
          value.type === type && (type === "rec" || value.game === targetId),
      );
    if (!chat) {
      if (type === "guide") await personal.loadContext("profile").catch(() => {});
      chat = draftChat(type, type === "guide" ? targetId : undefined);
      view.chats.push(chat);
    }
    if (type === "rec") view.activeRec = chat.id;
    else view.activeGuide = chat.id;
    await messages(chat);
    navigate(type === "rec" ? "recommend" : "guide", targetId);
  }
  function resultMessage(chat: ViewChat, result: AgentResult, index: number) {
    const ids: string[] = [];
    chat.reasons = {};
    for (const candidate of result.candidates) {
      let game = view.games.find(
        (value) => value.raw?.game_ref === candidate.game_ref,
      ) || view.games.find((value) => value.recommendationOnly && value.id === candidate.game_ref);
      if (!game) {
        game = {
          id: candidate.game_ref,
          name: candidate.title,
          tags: "",
          hours: null,
          owned: false,
          manual: false,
          last: 0,
          recommendationOnly: true,
        };
        if (candidate.steam_app_id) {
          view.covers[game.id] = defaultCovers[candidate.steam_app_id] || steamCover(candidate.steam_app_id);
        }
        view.games.push(game);
      }
      ids.push(game.id);
      chat.reasons[game.id] = candidate.reason;
    }
    chat.messages[index] = {
      ...chat.messages[index],
      role: "assistant",
      text: `可以先看看《${result.candidates[0].title}》。`,
      kind: "results",
      ids,
      candidates: result.candidates,
    };
  }
  async function send(text: string, action?: string) {
    const chat = view.current();
    if (!chat || !text.trim() || chat.pending) return;
    const available = capabilities?.modules[chat.type === "rec" ? "recommendation" : "guide"].available;
    if (available && !user?.settings.ai_context_consent) {
      notify(`请先在${chat.type === "rec" ? "推荐" : "攻略"}页同意 AI 授权。`);
      return;
    }
    if (!chat.serverId) {
      const target = view.game(chat.game || "");
      const value = await post<Chat>("/chat-sessions", {
        kind: chat.type === "rec" ? "recommendation" : "guide",
        game_ref: chat.type === "guide" ? target?.raw?.game_ref : null,
      });
      chat.serverId = value.id;
    }
    let minutes: number | null = null;
    if (chat.conditions.time !== "不限") {
      const value =
        chat.conditions.time === "自定义"
          ? chat.customTime || ""
          : chat.conditions.time;
      const match = value.match(/\d+(?:\.\d+)?/);
      minutes = match
        ? Math.round(Number(match[0]) * (/小时/.test(value) ? 60 : 1))
        : null;
      if (!minutes || minutes > 10080)
        throw new Error("请填写有效的可用时间（1～10080 分钟）。");
    }
    let task: Task;
    try {
      task = await post<Task>(`/chat-sessions/${chat.serverId}/turns`, {
        client_request_id: crypto.randomUUID(),
        message: text,
        action: action || (chat.type === "rec" ? "recommend" : "ask"),
        ...(chat.type === "rec"
          ? {
              conditions: {
                scope:
                  chat.conditions.scope === "owned"
                    ? "library_only"
                    : "allow_outside",
                available_minutes: minutes,
                energy:
                  (
                    {
                      想放松: "low",
                      一般: "medium",
                      愿意投入: "high",
                    } as Record<string, string>
                  )[chat.conditions.energy] || null,
                experience: chat.conditions.experience,
              },
            }
          : {
              background: chat.background,
              use_personal_record: chat.useRecord,
              game_version: chat.gameVersion,
              help_depth: action === "deepen" || action === "expand_existing" ? undefined : (
                {
                  给个方向: "hint",
                  具体步骤: "detailed",
                  直接解答: "solution",
                } as Record<string, string>
              )[chat.depth],
              spoiler_scope:
                chat.spoiler === "本题允许涉及后续"
                  ? "unrestricted"
                  : chat.spoiler === "仅讨论本题，不涉及后续" ? "current_game" : "current_progress",
              feedback: action === "feedback" ? { outcome: "ineffective" } : undefined,
            }),
      });
    } catch (error) {
      if (error instanceof ApiError && error.status === 501)
        notify(
          capabilities?.library_analysis
            ? `${chat.type === "rec" ? "推荐" : "攻略"}需要后端配置模型和 Tavily 搜索。`
            : `${chat.type === "rec" ? "推荐" : "攻略"} Agent 仅预留接口，尚未接入。`,
        );
      else throw error;
      return;
    }
    chat.pending = true;
    chat.recommendationProgress = [];
    chat.guideProgress = [];
    const sentDepth = chat.depth;
    chat.requestId = task.request_id;
    chat.draft = "";
    if (!chat.messages.length) {
      void api<Chat>(`/chat-sessions/${chat.serverId}`).then(({ title }) => {
        if (!disposed && title && view.chats.includes(chat) && chat.title !== title) {
          chat.title = title;
          render();
        }
      }).catch(() => {});
    }
    chat.messages.push({ role: "user", text });
    render();
    const source = new EventSource(task.events_url, { withCredentials: true });
    streams.add(source);
    const finish = async (result: AgentResult | null) => {
      if (!streams.delete(source)) return;
      source.close();
      chat.pending = false;
      if (chat.type === "rec") {
        await loadLibrary();
        await loadQueue();
        if (result) (chat.recommendationResults ??= {})[task.request_id] = result;
      } else if (result?.guide) {
        chat.guideResults = { ...chat.guideResults, [task.request_id]: result };
        if (sentDepth === chat.depth) chat.depth = guideDepthLabels[result.guide.depth];
      }
      await messages(chat, false);
      render();
    };
    source.addEventListener("result", (event) => {
      void finish(JSON.parse((event as MessageEvent).data).data).catch(fail);
    });
    source.addEventListener("snapshot", (event) => {
      void finish(JSON.parse((event as MessageEvent).data).result).catch(fail);
    });
    source.addEventListener("status", (event) => {
      const { data } = JSON.parse((event as MessageEvent).data);
      if (typeof data?.message !== "string" || chat.requestId !== task.request_id || !streams.has(source)) return;
      if (chat.type === "rec") {
        chat.recommendationProgress = [...(chat.recommendationProgress || []), data.message].slice(-14);
        if (view.state.page === "recommend" && view.current() === chat) renderRecommendationProgress(root, chat);
      } else {
        chat.guideProgress = [...(chat.guideProgress || []), data.message].slice(-14);
        if (view.state.page === "guide" && view.current() === chat) renderGuideProgress(root, chat);
      }
    });
    source.addEventListener("error", () => {
      if (!streams.delete(source)) return;
      source.close();
      chat.pending = false;
      notify("本轮执行未完成，已有记录和条件已保留。");
    });
  }
  async function readSteamGames() {
    if (steamSelection.loading || steamSelection.committing) return;
    const owner = user?.id;
    resetSteamSelection();
    const version = steamSelectionVersion;
    const request = new AbortController();
    steamPreviewRequest = request;
    const timeout = setTimeout(() => request.abort(), 70000);
    steamSelection.loading = true;
    view.state.importResult = "";
    render();
    try {
      const steam = await api<SteamState>("/integrations/steam", { signal: request.signal });
      if (disposed || user?.id !== owner || version !== steamSelectionVersion) return;
      steamState = steam;
      if (!steam.linked) {
        const link = await post<{ redirect_url: string | null }>("/integrations/steam/link");
        if (disposed || user?.id !== owner || version !== steamSelectionVersion) return;
        if (link.redirect_url) { location.assign(link.redirect_url); return; }
      }
      const preview = await api<SteamPreview>("/integrations/steam/previews", { method: "POST", signal: request.signal });
      if (disposed || user?.id !== owner || version !== steamSelectionVersion) return;
      steamSelection.preview = preview;
    } catch (error) {
      if (disposed || user?.id !== owner || version !== steamSelectionVersion) return;
      if (error instanceof ApiError && error.status === 401) { fail(error); return; }
      steamSelection.error = request.signal.aborted ? "读取列表超时，请重新读取。" : errorText(error);
    } finally {
      clearTimeout(timeout);
      if (version === steamSelectionVersion) {
        steamSelection.loading = false; steamPreviewRequest = null; render();
        if (steamSelection.preview) root.querySelector<HTMLElement>('[data-extension="steam-selection"]')?.scrollIntoView?.({ behavior: "smooth", block: "start" });
      }
    }
  }
  async function importGames(privateLibrary: boolean, selection?: { preview_id: string; app_ids: number[] }) {
    const owner = user?.id;
    const selectionVersion = steamSelectionVersion;
    const before = view.games.filter((game) => game.owned).length;
    const steam = await api<SteamState>("/integrations/steam");
    if (disposed || user?.id !== owner) return;
    steamState = steam;
    if (!steam.linked) {
      const link = await post<{ redirect_url: string | null }>(
        "/integrations/steam/link",
      );
      if (disposed || user?.id !== owner) return;
      if (link.redirect_url) {
        location.assign(link.redirect_url);
        return;
      }
    }
    const job = await post<ImportJob>(
      "/integrations/steam/imports?scenario=" +
        (privateLibrary ? "private" : "public"),
      selection,
      { "Idempotency-Key": crypto.randomUUID() },
    );
    if (disposed || user?.id !== owner) return;
    view.state.importResult = "正在读取游戏资料…";
    render();
    const poll = async () => {
      if (disposed || user?.id !== owner) return;
      if (selection && selectionVersion !== steamSelectionVersion) return;
      const result = await api<ImportJob>(
        "/integrations/steam/imports/" + job.id,
      );
      if (disposed || user?.id !== owner) return;
      if (selection && selectionVersion !== steamSelectionVersion) return;
      if (["queued", "running"].includes(result.status)) {
        const timer = setTimeout(() => {
          timers.delete(timer);
          void poll().catch((error) => {
            if (user?.id !== owner) return;
            if (selection && selectionVersion === steamSelectionVersion) { steamSelection.committing = false; steamSelection.error = errorText(error); }
            fail(error);
          });
        }, 500);
        timers.add(timer);
        return;
      }
      await loadLibrary();
      if (disposed || user?.id !== owner) return;
      if (selection && selectionVersion !== steamSelectionVersion) return;
      const added = Math.max(
        0,
        view.games.filter((game) => game.owned).length - before,
      );
      view.state.importResult =
        result.status === "succeeded"
          ? capabilities?.mode === "demo" && !selection
            ? added
              ? "导入演示完成：新增 1 款游戏，其余条目已保留。部分补充资料暂缺，可继续使用。"
              : "导入演示完成：游戏库已是最新，无重复添加。"
            : `导入完成：新增 ${result.counts.added}，更新 ${result.counts.updated}，未变更 ${result.counts.unchanged}`
          : capabilities?.mode === "demo"
            ? "无法读取示例账户的游戏资料。已有游戏与个人记录均已保留；你可以改为手动添加。"
            : ({
                STEAM_KEY_REJECTED: "Steam 拒绝了 API Key，请在下方检查或重新填写。",
                STEAM_NOT_CONFIGURED: "请先在下方填写并保存 Steam Web API Key。",
                STEAM_KEY_UNREADABLE: "保存的 Steam API Key 无法读取，请在下方重新填写并保存。",
                STEAM_KEY_CHANGED: "Key 已更改，请重新点击导入。",
                STEAM_DATA_UNAVAILABLE: "Steam 游戏详情不可见，请检查隐私设置后重试。",
                STEAM_PARTIAL_RESPONSE: "Steam 返回的资料不完整，已有游戏库已保留，请稍后重试。",
                STEAM_TIMEOUT: "连接 Steam 超时，已有游戏库已保留，请稍后重试。",
              } as Record<string, string>)[result.error_code || ""] || "无法读取 Steam 资料，已有游戏库已保留，请稍后重试。";
      if (selection) {
        steamSelection.committing = false;
        if (result.status === "succeeded") resetSteamSelection();
      }
      render();
      if (result.status === "succeeded" && capabilities?.game_metadata)
        void loadGameMetadata().catch(fail);
    };
    await poll();
  }
  function leaveAccount() {
    user = null;
    generation++;
    steamRefreshVersion++;
    resetSteamSelection();
    imageRequest?.abort();
    for (const timer of timers) clearTimeout(timer);
    timers.clear();
    clearTimeout(analysisPoll);
    clearTimeout(metadataPoll);
    gameMetadata = null;
    metadataLoading = metadataNeedsReload = false;
    analysisOpen = analysisLoading = consentPending = false;
    analysis = null;
    if (siteCapabilities) setSiteCapabilities(siteCapabilities);
    authVersion++;
    personal.reset();
    for (const stream of streams) stream.close();
    streams.clear();
    view.games = [];
    view.queue = [];
    view.records = {};
    view.prefs = [];
    view.proposals = [];
    view.history = [];
    view.chats = [view.newChat("rec")];
    view.activeRec = view.chats[0].id;
    view.activeGuide = null;
    libraryShowHidden = visibilityPending = false;
    navigate("login");
  }
  async function loadLibraryAnalysis(refresh = false) {
    if (analysisLoading || !user) return;
    clearTimeout(analysisPoll);
    const version = authVersion;
    analysisLoading = true;
    if (refresh || !analysis) render();
    try {
      const result = refresh
        ? await post<LibraryAnalysis>("/library-analysis/refresh")
        : await api<LibraryAnalysis>("/library-analysis");
      if (disposed || version !== authVersion) return;
      analysis = result;
      if (analysisOpen && view.state.page === "library" && ["queued", "running"].includes(result.status)) {
        analysisPoll = setTimeout(() => void loadLibraryAnalysis().catch(fail), 2500);
      }
    } finally {
      if (!disposed && version === authVersion) {
        analysisLoading = false;
        if (view.state.page === "library") render();
      }
    }
  }
  async function loadGameMetadata(refresh = false) {
    if (metadataLoading || !user || capabilities?.mode !== "real") return;
    clearTimeout(metadataPoll);
    const version = authVersion;
    metadataLoading = true;
    if (refresh) render();
    try {
      const result = refresh
        ? await post<GameMetadataStatus>("/library-metadata/refresh")
        : await api<GameMetadataStatus>("/library-metadata");
      if (disposed || version !== authVersion) return;
      const previous = gameMetadata;
      gameMetadata = result;
      if (result.queued || result.running) {
        metadataPoll = setTimeout(() => void loadGameMetadata().catch(fail), 2500);
      }
      if (previous?.ready !== result.ready || previous?.partial !== result.partial) metadataNeedsReload = true;
      if (metadataNeedsReload && view.state.page === "library") {
        metadataNeedsReload = false;
        await loadLibrary();
      }
    } finally {
      if (!disposed && version === authVersion) {
        metadataLoading = false;
        if (view.state.page === "library") render();
      }
    }
  }
  // Event delegation uses the reference attributes for templates and extensions.
  async function click(event: MouseEvent) {
    const button = (event.target as Element).closest<HTMLElement>(
      "[data-action]",
    );
    if (!button || !root.contains(button)) return;
    event.preventDefault();
    const action = button.dataset.action,
      id = button.dataset.id,
      chat = view.current();
    view.state.toast = "";
    if (action === "library-analysis") {
      analysisOpen = !analysisOpen;
      render();
      if (analysisOpen) await loadLibraryAnalysis();
      else clearTimeout(analysisPoll);
      return;
    }
    if (action === "refresh-library-analysis") {
      await loadLibraryAnalysis(true);
      return;
    }
    if (action === "refresh-game-metadata") {
      await loadGameMetadata(true);
      return;
    }
    if (action === "recommendation-consent") {
      if (!user || consentPending) return;
      const version = authVersion;
      consentPending = true;
      try {
        const saved = await patch<User>("/me/settings", { ai_context_consent: !user.settings.ai_context_consent });
        if (disposed || version !== authVersion) return;
        user = saved;
        render();
      } finally {
        if (version === authVersion) consentPending = false;
      }
      return;
    }
    if (action === "toggle-game-hidden") {
      const game = view.game(view.state.game);
      if (!game?.raw || visibilityPending) return;
      const owner = user?.id, token = authVersion;
      visibilityPending = true;
      render();
      try {
        const saved = await patch<Game>(`/library/${game.raw.id}`, {
          expected_revision: game.raw.revision, hidden: !game.raw.hidden,
        });
        if (disposed || user?.id !== owner || token !== authVersion) return;
        view.games = view.games.map((value) => value.id === game.id ? modelGame(saved) : value)
          .filter((value) => libraryShowHidden || !value.raw?.hidden);
        navigate("library");
        notify(saved.hidden ? "游戏已隐藏，资料已保留。勾选“显示隐藏游戏”可找回。" : "已取消隐藏，游戏已回到默认游戏库。");
      } finally {
        if (!disposed && user?.id === owner && token === authVersion) { visibilityPending = false; render(); }
      }
      return;
    }
    if (action?.startsWith("steam-select-") || action === "steam-list-more") {
      if (steamSelection.loading || steamSelection.committing) return;
      if (action === "steam-select-none") steamSelection.selected.clear();
      if (action === "steam-select-results") for (const game of filteredSteamGames(steamSelection)) steamSelection.selected.add(game.app_id);
      if (action === "steam-select-new") steamSelection.selected = new Set((steamSelection.preview?.items || []).filter(game => !game.already_imported).map(game => game.app_id));
      if (action === "steam-list-more") steamSelection.limit += 100;
      render(); return;
    }
    if (action === "steam-refresh-list") { await readSteamGames(); return; }
    if (action === "confirm-steam-import") {
      if (steamSelection.loading || steamSelection.committing || !steamSelection.preview || !steamSelection.selected.size) return;
      const owner = user?.id, version = steamSelectionVersion;
      steamSelection.committing = true;
      steamSelection.error = "";
      render();
      try { await importGames(false, { preview_id: steamSelection.preview.id, app_ids: [...steamSelection.selected] }); }
      catch (error) {
        if (disposed || user?.id !== owner || version !== steamSelectionVersion) return;
        steamSelection.committing = false; steamSelection.error = errorText(error); render(); throw error;
      }
      return;
    }
    if (action === "clear-steam-key") {
      if (steamKeyClearing || root.querySelector('form[data-form="steam-key"][aria-busy="true"]')) return;
      if (!window.confirm("确认清除你保存的 Steam API Key？已导入的游戏会保留。")) return;
      const owner = user?.id;
      steamKeyClearing = true;
      steamKeyNotice = null;
      render();
      try {
        await api("/integrations/steam/api-key", { method: "DELETE" });
        if (user?.id !== owner || disposed) return;
        resetSteamSelection();
        const field = root.querySelector<HTMLInputElement>('form[data-form="steam-key"] input');
        if (field) field.value = "";
        await refreshSteam();
        steamKeyNotice = { text: "你的 Key 已清除。站点提供 Key 时将自动使用站点配置。" };
      } catch (error) {
        if (user?.id === owner) steamKeyNotice = { text: errorText(error), error: true };
        throw error;
      } finally {
        steamKeyClearing = false;
        render();
      }
      return;
    }
    if (action === "upload-game-image") {
      const input = root.querySelector<HTMLInputElement>('[data-change="game-image"]');
      const file = input?.files?.[0] || (selectedImage?.gameId === view.state.game ? selectedImage.file : null);
      if (file) await saveImage(file, view.state.game);
      else {
        imageNotice = { gameId: view.state.game, text: "请先选择图片文件。", error: true };
        enhanceLibraryUI(root, view, capabilities, imageBusy, imageNotice);
      }
      return;
    }
    if (action === "delete-game") {
      const game = view.game(view.state.game);
      if (!game?.raw || deletePending.has(game.raw.id)) return;
      if (!window.confirm(`确认将《${game.name}》出库？\n这会永久删除游戏库条目、资料、图片和相关记录，无法恢复。`)) return;
      const entryId = game.raw.id;
      deletePending.add(entryId);
      try {
        await api(`/library/${entryId}?expected_revision=${game.raw.revision}`, { method: "DELETE" });
        view.games = view.games.filter((value) => value.id !== game.id);
        view.queue = view.queue.filter((id) => id !== game.id);
        view.chats = view.chats.filter((chat) => chat.game !== game.id);
        delete view.records[game.id];
        delete view.covers[game.id];
        navigate("library");
        notify("游戏已出库，相关记录已永久删除。");
        try {
          await loadLibrary();
          await loadQueue();
        } catch (error) {
          notify("游戏已删除，刷新列表失败：" + errorText(error));
        }
      } finally { deletePending.delete(entryId); }
      return;
    }
    if (action === "clear-game-image") {
      await saveImage("");
      return;
    }
    if (["library", "profile", "detail", "import"].includes(action || "")) {
      navigate(action!, id);
      return;
    }
    if (action === "recommend") {
      await openChat("rec");
      return;
    }
    if (action === "guide") {
      await openChat("guide", id);
      return;
    }
    if (action === "more") view.state.expanded = !view.state.expanded;
    if (action === "logout") {
      await post("/auth/logout");
      privacy.reset();
      leaveAccount();
      return;
    }
    if (action === "demo") {
      await authenticate("demo");
      return;
    }
    if (action === "auth-tab") {
      if (authPending) return;
      view.state.authTab = button.dataset.tab!;
    }
    if (action === "chip" && chat) {
      const value = button.dataset.value!,
        key = button.dataset.key;
      if (key === "experience")
        chat.conditions.experience = chat.conditions.experience.includes(value)
          ? chat.conditions.experience.filter((item) => item !== value)
          : [...chat.conditions.experience, value];
      else if (key === "scope" || key === "time" || key === "energy")
        chat.conditions[key] =
          key === "energy" && chat.conditions[key] === value ? "" : value;
      const wasFocused = document.activeElement === button;
      render();
      if (wasFocused) {
        const nextChip = [...root.querySelectorAll<HTMLButtonElement>('[data-action="chip"]')]
          .find((chip) => chip.dataset.key === key && chip.dataset.value === value);
        nextChip?.focus({ preventScroll: true });
      }
      return;
    }
    if (action === "new-chat")
      await createChat(
        button.dataset.type === "rec" ? "rec" : "guide",
        chat?.game,
      );
    if (action === "switch-chat") {
      const value = view.chats.find((item) => item.id === id);
      if (value) {
        if (value.type === "rec") view.activeRec = value.id;
        else view.activeGuide = value.id;
        await messages(value);
      }
    }
    if (action === "delete-chat") {
      const value = view.chats.find((item) => item.id === id);
      if (value?.serverId)
        await api(`/chat-sessions/${value.serverId}`, { method: "DELETE" });
      view.chats = view.chats.filter((item) => item.id !== id);
      if (value) {
        let next = [...view.chats]
          .reverse()
          .find(
            (item) =>
              item.type === value.type &&
              (value.type === "rec" || item.game === value.game),
          );
        if (!next) {
          next = draftChat(value.type, value.game);
          view.chats.push(next);
        }
        if (value.type === "rec") view.activeRec = next.id;
        else view.activeGuide = next.id;
      }
    }
    if (action === "cancel" && chat?.requestId) {
      await post(`/requests/${chat.requestId}/cancel`);
      chat.pending = false;
      for (const stream of streams) stream.close();
      streams.clear();
    }
    if (action === "another") {
      await send("换一批，保留当前条件", "replace");
      return;
    }
    if (action === "compare") {
      await send("比较一下这几款游戏", "compare");
      return;
    }
    if (action === "deeper" || action === "failed-attempt") {
      await send(
        action === "deeper"
          ? "请再具体一点，仍遵守当前剧透范围"
          : chat?.draft.trim() || "我试过了，仍然无效，请帮我调整",
        action === "deeper" ? "deepen" : "feedback",
      );
      return;
    }
    if (action === "profile-tab") {
      view.state.profileTab = button.dataset.tab!;
      render();
      if (capabilities?.modules.personal_info.available) {
        if (view.state.profileTab === "profile") await personal.loadContext("profile");
        if (view.state.profileTab === "review") await personal.loadProposals();
        if (view.state.profileTab === "settings") await personal.loadPolicies();
        if (view.state.profileTab === "history") await personal.loadHistory();
      }
    }
    if (action === "review" || action === "personal-settings" || action === "personal-history") {
      view.state.profileTab = action === "review" ? "review" : action === "personal-settings" ? "settings" : "history";
      navigate("profile");
      return;
    }
    if (action === "add-item" || action === "edit-item")
      view.state.edit = {
        id: action === "add-item" ? "new" : id!,
        target: button.dataset.target!,
      };
    if (action === "record-category") {
      const target = button.dataset.target!;
      const category = button.dataset.category!;
      await personal.loadContext(target);
      const current = (view.records[target] || []).filter((entry) => entry.category === category);
      view.state.edit = { id: current.length === 1 ? current[0].id : "new", target, category };
    }
    if (action === "edit-proposal")
      view.state.edit = { id: id!, target: "proposal" };
    if (action === "cancel-edit") view.state.edit = null;
    if (action === "lock-item" || action === "remove-item") {
      const target = button.dataset.target!;
      if (action === "lock-item") await personal.lockItem(target, id!);
      else await personal.removeItem(target, id!);
      notify(action === "lock-item" ? "条目锁定状态已更新。" : "条目已移除。");
      return;
    }
    if (action === "accept" || action === "reject") {
      await personal.review(id!, action === "accept" ? "accept" : "reject");
      notify(action === "accept" ? "修改已接受。" : "修改已拒绝。");
      return;
    }
    if (action === "undo") {
      await personal.undo(Number(button.dataset.index));
      notify("修改已撤销。");
      return;
    }
    if (action === "add-owned") {
      const game = view.game(id!);
      if (game?.raw) {
        await patch(`/library/${game.raw.id}`, {
          expected_revision: game.raw.revision,
          ownership: "owned",
        });
        await loadLibrary();
      }
    }
    if (action === "import-tab") {
      view.state.importTab = button.dataset.tab!;
      view.state.importResult = "";
    }
    if (action === "simulate-import" || action === "private-import") {
      if (action === "private-import") await importGames(true);
      else await readSteamGames();
      return;
    }
    render();
  }
  function input(event: Event) {
    const field = event.target as HTMLInputElement,
      chat = view.current(),
      key = field.dataset.input;
    if (field.dataset.change === "game-image") { selectImage(field); return; }
    if ((event as InputEvent).isComposing) composingFields.add(field);
    if (key === "steam-search" && !composingFields.has(field)) {
      steamSelection.search = field.value; steamSelection.limit = 100; render(); return;
    }
    if (key === "search") {
      if ((event as InputEvent).isComposing) searchComposing = true;
      if (!searchComposing) commitSearch(field);
    }
    if (key === "draft" && chat) chat.draft = field.value;
    if (key === "background" && chat) chat.background = field.value;
    if (key === "game-version" && chat) chat.gameVersion = field.value;
    if (key === "custom-time" && chat) chat.customTime = field.value;
  }
  function commitSearch(field: HTMLInputElement) {
    if (field.value === view.state.search) return;
    view.state.search = field.value;
    render();
  }
  function compositionStart(event: Event) {
    const field = event.target as HTMLElement;
    composingFields.add(field);
    if (field.dataset.input === "search") searchComposing = true;
  }
  function compositionEnd(event: Event) {
    const field = event.target as HTMLInputElement;
    composingFields.delete(field);
    if (field.dataset.input === "steam-search") { steamSelection.search = field.value; steamSelection.limit = 100; render(); return; }
    if (field.dataset.input !== "search") return;
    searchComposing = false;
    commitSearch(field);
  }
  function focusOut(event: Event) {
    composingFields.delete(event.target as Element);
    if ((event.target as HTMLElement).dataset.input === "steam-search") { compositionEnd(event); return; }
    if (searchComposing) compositionEnd(event);
  }
  async function change(event: Event) {
    const field = event.target as HTMLInputElement,
      key = field.dataset.change,
      chat = view.current();
    // Ordinary named form controls are uncontrolled inputs, not view actions.
    // Their native change/blur must not rebuild the page and discard the form.
    if (!key) return;
    if (key === "show-hidden") {
      if (visibilityPending) return;
      const previous = libraryShowHidden, owner = user?.id, token = authVersion;
      libraryShowHidden = field.checked;
      visibilityPending = true;
      render();
      try { await loadLibrary(); await loadQueue(); }
      catch (error) {
        if (user?.id === owner && token === authVersion) libraryShowHidden = previous;
        throw error;
      } finally {
        if (!disposed && user?.id === owner && token === authVersion) { visibilityPending = false; render(); }
      }
      return;
    }
    if (key === "steam-game") {
      const id = Number(field.dataset.appId);
      if (field.checked) steamSelection.selected.add(id); else steamSelection.selected.delete(id);
      render(); return;
    }
    if (key === "game-image") {
      selectImage(field);
      return;
    }
    if (key === "sort") {
      view.state.sort = field.value;
      view.state.expanded = false;
    }
    if (key === "mode") {
      const modes = { "自己管理": "manual", "审核后更新": "review", "AI 管理": "automatic", "部分 AI 管理": "per_category" } as const;
      render();
      await personal.setPolicy("*", modes[field.value as keyof typeof modes]);
    }
    if (key === "rule") {
      const modes = { "自动采用": "automatic", "审核后采用": "review", "仅手动": "manual" } as const;
      render();
      await personal.setPolicy(field.dataset.key!, modes[field.value as keyof typeof modes]);
    }
    if (key === "use-record" && chat) {
      chat.useRecord = field.checked;
      if (field.checked && chat.game && capabilities?.modules.guide.available &&
        capabilities.modules.personal_info.available) {
        render();
        await personal.loadContext(chat.game);
      }
    }
    if (key === "depth" && chat) chat.depth = field.value;
    if (key === "spoiler" && chat) chat.spoiler = field.value;
    render();
  }
  async function submit(event: Event) {
    const form = event.target as HTMLFormElement;
    if (!form.dataset.form) return;
    event.preventDefault();
    const data = new FormData(form),
      type = form.dataset.form;
    if (type === "auth") {
      if (authPending) return;
      const username = String(data.get("username") || "").trim();
      const password = String(data.get("password") || "");
      if (Array.from(username).length < 3 || Array.from(username).length > 64) {
        notify("用户名需要 3～64 个字符。");
        return;
      }
      if (Array.from(password).length < 10 || Array.from(password).length > 128) {
        notify("密码需要 10～128 位。");
        return;
      }
      if (
        view.state.authTab === "register" &&
        data.get("password") !== data.get("confirm")
      ) {
        notify("两次密码输入不一致，请重新填写。");
        return;
      }
      await authenticate(view.state.authTab === "register" ? "register" : "login", { username, password });
      return;
    }
    if (!user) return;
    if (type === "steam-key") {
      if (steamKeyClearing) return;
      const owner = user.id;
      steamKeyNotice = null;
      try {
        const result = await api<Pick<SteamState, "api_key_configured" | "api_key_source" | "api_key_updated_at">>("/integrations/steam/api-key", {
          method: "PUT", body: JSON.stringify({ api_key: String(data.get("api_key") || "").trim() }),
        });
        if (disposed || user?.id !== owner) return;
        steamState = { linked: false, steam_id: null, last_success_at: null, latest_import: null, ...steamState, ...result };
        steamKeyVersion++;
        resetSteamSelection();
        form.reset();
        steamKeyNotice = { text: "Key 已保存，立即生效。现在可以关联 Steam 并导入；有效性将在实际导入时检查。" };
        render();
      } catch (error) {
        if (user?.id === owner) steamKeyNotice = { text: errorText(error), error: true };
        throw error;
      }
      return;
    }
    if (type === "chat") {
      await send(String(data.get("question") || ""));
      return;
    }
    if (type === "item") {
      const category = String(data.get("category") || "").trim();
      const value = category === freeProfileCategory
        ? { title: String(data.get("noteTitle") || "").trim(), detail: String(data.get("text") || "").trim() }
        : profileFormValue(data, category);
      const saved = await personal.saveItem(form.dataset.target!, form.dataset.id!, category, value);
      if (!saved) return;
      view.state.edit = null;
      notify("个人记录已保存。");
      return;
    }
    if (type === "proposal") {
      await personal.editAndAccept(form.dataset.id!, data);
      view.state.edit = null;
      notify("修改已保存并接受。");
      return;
    }
    if (type === "game-facts") {
      const game = view.game(view.state.game);
      if (game?.raw) {
        await patch(`/library/${game.raw.id}`, {
          expected_revision: game.raw.revision,
          tags: String(data.get("tags")).trim(),
          note: String(data.get("note")).trim(),
        });
        await loadLibrary();
        notify("用户补充已保存，平台原始数据保持不变。");
      }
      return;
    }
    if (type === "manual") {
      const name = String(data.get("name") || "").trim();
      if (!name) throw new Error("请输入游戏名称，不能只填空格。");
      const record = String(data.get("record") || "").trim();
      if (record && !capabilities?.modules.personal_info.available)
        throw new Error("画像模块尚未接入，个人记录暂不能保存；清空个人记录后可单独添加游戏。");
      const hours = String(data.get("hours") || "").trim();
      const created = await post<Game>("/library", {
        display_name: name,
        ownership:
          data.get("ownership") === "unowned"
            ? "not_owned"
            : data.get("ownership"),
        tags: String(data.get("tags") || "").trim() || "待补充",
        manual_playtime_minutes: hours ? Math.round(Number(hours) * 60) : null,
      });
      await loadLibrary();
      if (record) {
        try {
          await personal.saveItem(created.external_id || created.id, "new", "个人记录", record);
        } catch (error) {
          navigate("detail", created.external_id || created.id);
          notify("游戏已添加，个人记录未保存：" + errorText(error));
          return;
        }
      }
      navigate("detail", created.external_id || created.id);
      notify("游戏已添加，封面与外部身份暂待匹配。");
    }
  }
  const onClick = (event: Event) => {
    const owner = user?.id;
    void click(event as MouseEvent).catch((error) => { if (!owner || user?.id === owner) fail(error); });
  };
  const onChange = (event: Event) => {
    void change(event).catch(fail);
  };
  const onCoverError = (event: Event) => {
    const img = event.target;
    if (!(img instanceof HTMLImageElement) ||
        !img.matches(".el-cover > img, .el-detail-hero > img.el-detail-art, .el-result > img")) return;
    const url = img.getAttribute("src");
    if (!url) return;

    failedCoverUrls.add(url);
    const fallback = document.createElement("div");
    fallback.className = `el-fallback ${img.className}`;
    fallback.textContent = img.alt;
    img.replaceWith(fallback);
  };
  const onSubmit = (event: Event) => {
    const form = event.target as HTMLFormElement;
    if (!form.dataset.form) return;
    event.preventDefault();
    const key = formKey(form);
    if (pendingForms.has(key) || [...form.querySelectorAll("input, textarea")].some((field) => composingFields.has(field))) return;
    pendingForms.add(key);
    // submit() snapshots FormData before its first await. Busy styling never
    // disables fields or removes their values from the submitted payload.
    const request = submit(event);
    applyPendingForms();
    void request.then(
      () => { pendingForms.delete(key); applyPendingForms(); },
      (error) => { pendingForms.delete(key); fail(error); applyPendingForms(); },
    );
  };
  root.addEventListener("click", onClick);
  root.addEventListener("input", input, true);
  root.addEventListener("compositionstart", compositionStart);
  root.addEventListener("compositionend", compositionEnd);
  root.addEventListener("focusout", focusOut);
  root.addEventListener("change", onChange, true);
  root.addEventListener("error", onCoverError, true);
  root.addEventListener("submit", onSubmit);
  const observer = new ResizeObserver((entries) => {
    const width = entries[0].contentRect.width,
      padding = width < 720 ? 36 : 60,
      columns = Math.max(
        2,
        Math.min(7, Math.floor((width - padding + 20) / 155)),
      );
    if (columns !== view.state.cols) {
      view.state.cols = columns;
      if (view.state.page === "library") render();
    }
  });
  observer.observe(root);
  view.state.page = "login";
  render();
  const initialAuthVersion = authVersion;
  const capabilitiesRequest = api<Capabilities>("/capabilities").then((value) => {
      if (!disposed) { setSiteCapabilities(value); render(); }
      return value;
    });
  void Promise.allSettled([
    capabilitiesRequest,
    api<User>("/me"),
  ])
    .then(async (results) => {
      if (disposed || authVersion !== initialAuthVersion) return;
      if (results[0].status === "fulfilled") setSiteCapabilities(results[0].value);
      if (results[1].status === "fulfilled") await signedIn(results[1].value);
      else {
        if (!(
          results[1].reason instanceof ApiError &&
          results[1].reason.status === 401
        ))
          fail(results[1].reason);
        render();
      }
    })
    .catch(fail);
  return () => {
    disposed = true;
    clearTimeout(analysisPoll);
    clearTimeout(metadataPoll);
    privacy.reset();
    generation++;
    imageRequest?.abort();
    steamPreviewRequest?.abort();
    observer.disconnect();
    for (const stream of streams) stream.close();
    for (const timer of timers) clearTimeout(timer);
    root.removeEventListener("click", onClick);
    root.removeEventListener("input", input, true);
    root.removeEventListener("compositionstart", compositionStart);
    root.removeEventListener("compositionend", compositionEnd);
    root.removeEventListener("focusout", focusOut);
    root.removeEventListener("change", onChange, true);
    root.removeEventListener("error", onCoverError, true);
    root.removeEventListener("submit", onSubmit);
  };
}
