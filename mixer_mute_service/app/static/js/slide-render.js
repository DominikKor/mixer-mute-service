// Mixer Mute Service UI (slide-render.js): draws a song slide as the display PC shows it.
// Classic script without dependencies: the main page (before songs.js) and the
// phone remote (remote-songs.html) both load it. Only the drawing lives here;
// songNumberText() (songs.js) is used where the main page has it.

// Slide drawing. The service lays songs out (app/slide_layout.py: one slide
// per verse, one size per song and screen, line breaks) and sends
// the first screen's layout with the song ("shown", "layout"); here the lines
// are only drawn, scaled from that screen into the box, like _draw_slide() in
// desktop_agent/show_image_agent.py draws them on the display PC.
// Keep SLIDE/PREVIEW in sync with both (tests/test_slide_parity.py).
// padX/padY: the small margins of current display agents; a layout made for an
// agent from before them carries its own ("pad", the old wider ones).
const SLIDE = { padX: 0.02, padY: 0.025, titleH: 0.12, copyH: 0.08, line: 1.25 };
// The copyright as the service lays it out (draw.copy: {px, lines}): gap
// free above it in its size; its last line ends at the bottom margin.
const COPY = { gap: 0.6 };
// Next-slide preview: grey, the text colour mixed into the background.
const PREVIEW = { mix: 0.45 };
// The song's number under the title on the title slide ("GHS 440"): 3/4 of
// the title's size, only a little muted, a gap of 0.35 of the title's size
// above it. The title's own size comes from the service (TITLE_SCALE).
const SUBTITLE = { scale: 0.75, gap: 0.35, mix: 0.85 };

// Height of the number under the title for a title of size px (0 without one).
function subtitleHeight(px, subtitle) {
  return subtitle ? (SUBTITLE.gap + SUBTITLE.scale * SLIDE.line) * px : 0;
}

function mixColor(fg, bg, amount) {
  const a = parseInt(fg.slice(1), 16), b = parseInt(bg.slice(1), 16);
  return "#" + [16, 8, 0].map(s => {
    const x = (b >> s) & 255, y = (a >> s) & 255;
    return Math.round(x + (y - x) * amount).toString(16).padStart(2, "0");
  }).join("");
}

// [boxW, boxH] of the lyrics on a W x H screen: less the margins and this
// slide's title and copyright rows. Same as slide_box() in app/slide_layout.py.
// pad: [padX, padY] of the screen's agent (default: SLIDE's); copyH: the
// laid-out copyright's height (default: the fixed row).
function slideBox(W, H, title, copyright, pad = [SLIDE.padX, SLIDE.padY], copyH = null) {
  const [padX, padY] = pad;
  const copyRow = copyH === null ? SLIDE.copyH * H : copyH;
  return [W - 2 * padX * W, H - 2 * padY * H - (title ? SLIDE.titleH * H : 0) - (copyright ? copyRow : 0)];
}

// How many lines fit above bottom (the text never runs into the copyright).
// Same as _visible_lines() in the display agent.
function visibleSlideLines(count, top, px, bottom) {
  return bottom - top >= px ? Math.max(0, Math.min(count, Math.floor((bottom - top - px) / (px * SLIDE.line)) + 1)) : 0;
}

function songSlideFont(px, settings, bold = false) {
  return `${bold ? "700 " : ""}${px}px "${settings.font}", Verdana, sans-serif`;
}

// slide: {text, title, copyright, subtitle, align, blank, draw, screen, pad} from songSlide();
// draw: {px, lines, overflow, preview, top} as laid out for a screen [W, H]. Without
// it (not laid out yet) the text is shown plainly at the set size.
// size: the box's {w, h} if known (slideBoxSize).
function renderSlide(box, slide, settings, size = null) {
  const W = size ? size.w : box.clientWidth, H = size ? size.h : box.clientHeight;
  box.replaceChildren();
  box.style.background = settings.background_color;
  box.style.color = settings.text_color;
  // A verse too long for its slide even at the smallest size: cut ("zu lang").
  box.classList.toggle("slide-overflow", !!(slide.draw && slide.draw.overflow && !slide.blank));
  if (!W || !H || slide.blank) return;
  const align = slide.align || settings.text_align || "center";
  // The screen the layout was made for, scaled into the box and centred in it.
  const [SW, SH] = slide.screen || [1920, 1080];
  const k = Math.min(W / SW, H / SH);
  const ox = (W - SW * k) / 2, oy = (H - SH * k) / 2;
  const pad = slide.pad || [SLIDE.padX, SLIDE.padY];
  const padX = pad[0] * SW, padY = pad[1] * SH;
  const titleH = slide.title ? SLIDE.titleH * SH : 0;
  // The copyright as laid out (always on the screen), else the old fixed row.
  const copy = slide.copyright && slide.draw && slide.draw.copy ? slide.draw.copy : null;
  const copyH = !slide.copyright ? 0 : copy ? (COPY.gap + copy.lines.length * SLIDE.line) * copy.px : SLIDE.copyH * SH;
  const [, boxH] = slideBox(SW, SH, !!slide.title, !!slide.copyright, pad, copyH);
  const place = (el, top, px, color, bold = false) => {
    el.style.top = `${oy + top * k}px`;
    el.style.font = songSlideFont(px * k, settings, bold);
    el.style.textAlign = align;
    el.style.left = `${ox + padX * k}px`;
    el.style.right = `${ox + padX * k}px`;
    el.style.padding = "0";   // the margins are in left/right (title and copyright too)
    if (color) el.style.color = color;
    box.appendChild(el);
  };
  const line = (text, cls) => {
    const el = document.createElement("div");
    el.className = cls;
    el.textContent = text;
    return el;
  };
  if (slide.draw) {
    const { px, lines, preview } = slide.draw;
    const under = subtitleHeight(px, !!slide.subtitle);
    // Where the service starts the slide ("top": lyrics at the top of the box, the
    // title slide centred); without it (an agent from before) centred in the box.
    // Text taller than the box starts at its top and is cut.
    const top = typeof slide.draw.top === "number" ? slide.draw.top
      : padY + titleH + Math.max(0, (boxH - lines.length * px * SLIDE.line - under) / 2);
    const shown = visibleSlideLines(lines.length, top, px, padY + titleH + boxH - under);
    lines.slice(0, shown).forEach((text, i) => place(line(text, "slide-line"), top + i * px * SLIDE.line, px));
    if (slide.subtitle) {
      place(line(slide.subtitle, "slide-line slide-sub"), top + shown * px * SLIDE.line + SUBTITLE.gap * px,
        SUBTITLE.scale * px, mixColor(settings.text_color, settings.background_color, SUBTITLE.mix));
    }
    if (preview && preview.lines.length) {
      const grey = mixColor(settings.text_color, settings.background_color, PREVIEW.mix);
      const previewTop = padY + titleH + boxH - preview.lines.length * preview.px * SLIDE.line;
      preview.lines.forEach((text, i) =>
        place(line(text, "slide-line slide-next"), previewTop + i * preview.px * SLIDE.line, preview.px, grey));
    }
  } else if (slide.text) {
    const el = line(slide.text, "slide-line slide-plain");
    place(el, padY + titleH, settings.font_size * SH / 1080);
  }
  if (slide.title) place(line(slide.title, "slide-title"), padY + titleH / 2, 0.05 * SH, null, true);
  if (copy) {
    const copyTop = SH - padY - copy.lines.length * copy.px * SLIDE.line;
    copy.lines.forEach((text, i) => place(line(text, "slide-line slide-copyline"), copyTop + i * copy.px * SLIDE.line, copy.px));
  } else if (slide.copyright) place(line(slide.copyright, "slide-copy"), SH - padY - copyH / 2, 0.026 * SH);
}

// ---- drawn again only when it changed -------------------------------------------
// A press must show its slide at once, also on a PC whose CPU is busy with OBS.
// So the live previews are drawn only when their slide, look or size is another
// one, and the box's size is remembered: asking for it (clientWidth) after
// anything was written makes the browser lay out the whole page first.

// Write only what is different: an equal text written again is laid out again.
function putNew(el, prop, value) {
  if (el[prop] !== value) el[prop] = value;
}

const SLIDE_SIZES = new WeakMap();   // box -> {w, h}
// Made here, before any script watches a box itself: these sizes are the first to be told.
const SLIDE_SIZE_WATCH = typeof ResizeObserver === "undefined" ? null
  : new ResizeObserver(entries => entries.forEach(entry => SLIDE_SIZES.set(entry.target, slideSizeNow(entry.target))));

function slideSizeNow(box) { return { w: box.clientWidth, h: box.clientHeight }; }

function slideBoxSize(box) {
  let size = SLIDE_SIZES.get(box);
  if (!size) {
    size = slideSizeNow(box);
    if (SLIDE_SIZE_WATCH) {
      SLIDE_SIZES.set(box, size);
      SLIDE_SIZE_WATCH.observe(box);
    }
  }
  return size;
}

// renderSlide() for a box that shows one slide after the other; false if it showed this one already.
function renderLiveSlide(box, slide, settings) {
  const size = slideBoxSize(box);
  const sig = JSON.stringify([size.w, size.h, slide, settings]);
  if (box.slideSig === sig) return false;
  box.slideSig = sig;
  renderSlide(box, slide, settings, size);
  return true;
}

// The slides as shown: from the service ("shown": with "Titelfolie" a title
// slide first, then one per verse or refrain), else (a song not laid
// out yet) the song's own. Slide numbers (live, show, thumbnails, the dock)
// count these. Same as SongService.slides().
function songDisplaySlides(song, settings) {
  if (Array.isArray(song.shown)) return song.shown;
  return settings.title_slide !== false
    ? [{ key: "Titel", text: song.title, title_slide: true }, ...song.slides] : song.slides;
}

// What the display PC shows for slide i: the title slide (title centred,
// copyright below), else the lyrics with title and copyright on the first
// slide (only without a title slide); with the service's layout of it (draw).
function songSlide(song, index, settings) {
  const slides = songDisplaySlides(song, settings);
  const slide = slides[index];
  if (!slide) return { blank: true };
  const layout = song.layout;
  const drawn = layout && Array.isArray(layout.slides) && layout.slides.length === slides.length
    ? { draw: layout.slides[index], screen: [layout.width, layout.height], ...(layout.pad ? { pad: layout.pad } : {}) } : {};
  if (slide.title_slide) {
    // The song's number under the title: as the service sends it, else (not laid out yet) as the program shows it.
    const subtitle = "subtitle" in slide || Array.isArray(song.shown) ? slide.subtitle || ""
      : typeof songNumberText === "function" ? songNumberText(song) : "";
    return { text: slide.text, title: "", copyright: settings.show_copyright ? song.copyright : "", subtitle, align: "center", ...drawn };
  }
  const first = "title_row" in slide ? null : index === 0;
  return {
    text: slide.text,
    title: (first === null ? slide.title_row : settings.show_title && first) ? song.title : "",
    copyright: (first === null ? slide.copyright_row : settings.show_copyright && first) ? song.copyright : "",
    ...drawn,
  };
}
