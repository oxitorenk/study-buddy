import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps/app-with-deps";

interface OpenPayload {
  status?: string;
  course_name?: string;
  unit_name?: string;
  pdf_page?: number;
  book_page?: number | null;
  total_pages?: number;
  highlight_text?: string;
  message?: string;
}

interface RenderPayload {
  status?: string;
  course_name?: string;
  unit_name?: string;
  pdf_page?: number;
  book_page?: number | null;
  total_pages?: number;
  highlighted?: boolean;
  zoom?: number;
  image_data_url?: string;
  message?: string;
}

const state = {
  courseName: "",
  unitName: "",
  pdfPage: 1,
  bookPage: null as number | null,
  totalPages: 0,
  highlightText: "",
  zoom: 1.5,
  loading: false,
};

const elHeaderTitle = document.getElementById("header-title") as HTMLElement;
const elHeaderSub = document.getElementById("header-sub") as HTMLElement;
const elPageInfo = document.getElementById("page-info") as HTMLElement;
const elZoomInfo = document.getElementById("zoom-info") as HTMLElement;
const elPrevBtn = document.getElementById("btn-prev") as HTMLButtonElement;
const elNextBtn = document.getElementById("btn-next") as HTMLButtonElement;
const elZoomOutBtn = document.getElementById("btn-zoom-out") as HTMLButtonElement;
const elZoomResetBtn = document.getElementById("btn-zoom-reset") as HTMLButtonElement;
const elZoomInBtn = document.getElementById("btn-zoom-in") as HTMLButtonElement;
const elStage = document.getElementById("stage") as HTMLElement;
const elStatus = document.getElementById("status") as HTMLElement;
const elImg = document.getElementById("page-img") as HTMLImageElement;
const elEmpty = document.getElementById("empty-state") as HTMLElement;

const app = new App({ name: "Study Buddy PDF Viewer", version: "0.1.0" }, {});

function parseToolResult<T>(result: unknown): T | null {
  if (!result || typeof result !== "object") return null;
  const r = result as {
    structuredContent?: unknown;
    content?: Array<{ type?: string; text?: string }>;
  };
  if (r.structuredContent && typeof r.structuredContent === "object") {
    return r.structuredContent as T;
  }
  const textBlock = r.content?.find((c) => c.type === "text" && typeof c.text === "string");
  if (textBlock?.text) {
    try {
      return JSON.parse(textBlock.text) as T;
    } catch {
      return null;
    }
  }
  return null;
}

function updateToolbar(): void {
  const hasDoc = Boolean(state.courseName && state.unitName && state.totalPages > 0);
  elHeaderTitle.textContent = state.courseName || "AÖF PDF Görüntüleyici";
  elHeaderSub.textContent = state.unitName || "Ders kitabından alıntı sayfasını inceleyin";

  if (hasDoc) {
    const bookSuffix =
      state.bookPage !== null && state.bookPage !== undefined
        ? ` (Kitap s. ${state.bookPage})`
        : "";
    elPageInfo.textContent = `Sayfa ${state.pdfPage} / ${state.totalPages}${bookSuffix}`;
  } else {
    elPageInfo.textContent = "Sayfa - / -";
  }

  const pct = Math.round((state.zoom / 1.5) * 100);
  elZoomInfo.textContent = `${pct}%`;

  elPrevBtn.disabled = state.loading || !hasDoc || state.pdfPage <= 1;
  elNextBtn.disabled = state.loading || !hasDoc || state.pdfPage >= state.totalPages;
  elZoomOutBtn.disabled = state.loading || !hasDoc || state.zoom <= 0.9;
  elZoomResetBtn.disabled = state.loading || !hasDoc;
  elZoomInBtn.disabled = state.loading || !hasDoc || state.zoom >= 2.7;
}

function showEmpty(message: string): void {
  elImg.style.display = "none";
  elStatus.style.display = "none";
  elEmpty.style.display = "flex";
  const msgEl = elEmpty.querySelector("p");
  if (msgEl) msgEl.textContent = message;
  updateToolbar();
}

function showLoading(message: string): void {
  elEmpty.style.display = "none";
  elStatus.style.display = "block";
  elStatus.textContent = message;
  updateToolbar();
}

async function fetchAndRenderPage(useHighlight: boolean): Promise<void> {
  if (!state.courseName || !state.unitName) {
    showEmpty("Bir ders ve ünite açmak için sohbetten soru analizi yapın veya sayfa isteyin.");
    return;
  }

  state.loading = true;
  showLoading("Sayfa hazırlanıyor...");

  try {
    const res = await app.callServerTool({
      name: "render_pdf_page_app",
      arguments: {
        course_name: state.courseName,
        unit_name: state.unitName,
        pdf_page: state.pdfPage,
        highlight_text: useHighlight ? state.highlightText : "",
        zoom: state.zoom,
      },
    });
    const data = parseToolResult<RenderPayload>(res);
    if (!data || data.status !== "OK" || !data.image_data_url) {
      showEmpty(data?.message || "PDF sayfası yüklenemedi.");
      return;
    }

    state.pdfPage = data.pdf_page ?? state.pdfPage;
    state.totalPages = data.total_pages ?? state.totalPages;
    state.bookPage = data.book_page ?? null;

    elEmpty.style.display = "none";
    elStatus.style.display = "none";
    elImg.src = data.image_data_url;
    elImg.style.display = "block";
    elStage.scrollTop = 0;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    showEmpty(`Sayfa yüklenirken hata oluştu: ${msg}`);
  } finally {
    state.loading = false;
    updateToolbar();
  }
}

elPrevBtn.addEventListener("click", () => {
  if (state.pdfPage > 1 && !state.loading) {
    state.pdfPage -= 1;
    void fetchAndRenderPage(false);
  }
});

elNextBtn.addEventListener("click", () => {
  if (state.pdfPage < state.totalPages && !state.loading) {
    state.pdfPage += 1;
    void fetchAndRenderPage(false);
  }
});

elZoomOutBtn.addEventListener("click", () => {
  if (!state.loading) {
    state.zoom = Math.max(0.9, Math.round((state.zoom - 0.3) * 10) / 10);
    void fetchAndRenderPage(true);
  }
});

elZoomResetBtn.addEventListener("click", () => {
  if (!state.loading) {
    state.zoom = 1.5;
    void fetchAndRenderPage(true);
  }
});

elZoomInBtn.addEventListener("click", () => {
  if (!state.loading) {
    state.zoom = Math.min(2.7, Math.round((state.zoom + 0.3) * 10) / 10);
    void fetchAndRenderPage(true);
  }
});

// Register handlers BEFORE connect() so no host notification is missed.
app.ontoolinput = ({ arguments: args }) => {
  const input = (args ?? {}) as OpenPayload;
  if (input.course_name && input.unit_name) {
    state.courseName = input.course_name;
    state.unitName = input.unit_name;
    state.pdfPage = input.pdf_page ?? 1;
    state.highlightText = input.highlight_text ?? "";
    showLoading("PDF sayfası açılıyor...");
  }
};

app.ontoolresult = (result) => {
  const data = parseToolResult<OpenPayload>(result);
  if (!data || data.status === "EMPTY" || !data.course_name || !data.unit_name) {
    showEmpty(
      data?.message ||
        "Henüz açık bir ders sayfası yok. /study-buddy-help ile bir soru sorduğunuzda ilgili kitap sayfası burada otomatik açılır."
    );
    return;
  }
  if (data.status && data.status !== "OK") {
    showEmpty(data.message || "İstenen ders veya ünite bulunamadı.");
    return;
  }

  state.courseName = data.course_name;
  state.unitName = data.unit_name;
  state.pdfPage = data.pdf_page ?? 1;
  state.bookPage = data.book_page ?? null;
  state.totalPages = data.total_pages ?? 1;
  state.highlightText = data.highlight_text ?? "";
  void fetchAndRenderPage(Boolean(state.highlightText));
};

app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function init(): Promise<void> {
  updateToolbar();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

void init();
