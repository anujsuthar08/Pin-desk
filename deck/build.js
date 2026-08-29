const pptxgen = require("pptxgenjs");
const path = require("path");

const ASSETS = path.join(__dirname, "..", "assets");

// Palette matches the dashboard exactly, so the deck and the live product
// read as one system rather than two separately-designed things.
const BG = "0E1117";
const SURFACE = "161A23";
const BORDER = "262B36";
const TEXT = "E6E9EF";
const MUTED = "8B93A7";
const GREEN = "3FB950";
const RED = "F85149";
const AMBER = "D29922";
const BLUE = "58A6FF";
const WHITE = "FFFFFF";

const FONT_HEAD = "Bookman Old Style";
const FONT_BODY = "Calibri";
const FONT_MONO = "Consolas";

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.3 x 7.5
const PW = 13.333, PH = 7.5;

function dot(slide, x, y, color, r = 0.045) {
  slide.addShape("ellipse", { x: x - r, y: y - r, w: r * 2, h: r * 2, fill: { color }, line: { type: "none" } });
}

function card(slide, x, y, w, h, opts = {}) {
  slide.addShape("roundRect", {
    x, y, w, h,
    rectRadius: 0.09,
    fill: { color: opts.fill || SURFACE },
    line: { color: opts.line || BORDER, width: 1 },
    shadow: opts.shadow === false ? undefined : {
      type: "outer", color: "000000", opacity: 0.35, blur: 10, offset: 3, angle: 90,
    },
  });
}

function kicker(slide, text, x, y, color = MUTED) {
  slide.addText(text.toUpperCase(), {
    x, y, w: 6, h: 0.3, fontFace: FONT_MONO, fontSize: 11, color,
    charSpacing: 2, isTextBox: true, margin: 0,
  });
}

function pageNum(slide, n) {
  slide.addText(String(n).padStart(2, "0"), {
    x: PW - 0.7, y: PH - 0.45, w: 0.5, h: 0.3, fontFace: FONT_MONO, fontSize: 10,
    color: MUTED, align: "right", isTextBox: true, margin: 0,
  });
}

function bgSlide(fill = BG) {
  const slide = pres.addSlide();
  slide.background = { color: fill };
  return slide;
}

// ---------------------------------------------------------------- 1. Title
{
  const slide = bgSlide();
  // soft radial-ish glow, approximated with layered translucent ellipses
  slide.addShape("ellipse", { x: 8.6, y: -1.6, w: 7, h: 7, fill: { color: GREEN, transparency: 92 }, line: { type: "none" } });
  slide.addShape("ellipse", { x: 9.6, y: -0.6, w: 4.6, h: 4.6, fill: { color: GREEN, transparency: 88 }, line: { type: "none" } });

  dot(slide, 0.95, 1.15, GREEN);
  slide.addText("ALPACA AI TRADING AGENTS HACKATHON  ·  TEAM GASBIN", {
    x: 1.15, y: 0.95, w: 9, h: 0.4, fontFace: FONT_MONO, fontSize: 12, color: MUTED,
    charSpacing: 1.5, isTextBox: true, margin: 0,
  });

  slide.addText("Pin Desk", {
    x: 0.9, y: 2.55, w: 11, h: 1.7, fontFace: FONT_HEAD, bold: true, fontSize: 72, color: WHITE,
    isTextBox: true, margin: 0,
  });
  slide.addText("An autonomous options desk that maps dealer gamma to find where the market gets pinned — and knows when not to trade.", {
    x: 0.95, y: 4.15, w: 9.6, h: 0.9, fontFace: FONT_BODY, fontSize: 20, color: "C7CDDB",
    isTextBox: true, margin: 0, lineSpacingMultiple: 1.25,
  });

  const chips = ["DEALER GAMMA", "12 RISK GATES", "LLM CAN ONLY SHRINK", "ALPACA TRADING API + CLI"];
  let cx = 0.95;
  chips.forEach((c) => {
    const w = 0.22 + c.length * 0.105;
    slide.addShape("roundRect", { x: cx, y: 5.55, w, h: 0.42, rectRadius: 0.21, fill: { color: SURFACE }, line: { color: BORDER, width: 1 } });
    slide.addText(c, { x: cx, y: 5.55, w, h: 0.42, fontFace: FONT_MONO, fontSize: 10.5, color: "AEB6C9", align: "center", valign: "middle", isTextBox: true, margin: 0, charSpacing: 0.5 });
    cx += w + 0.18;
  });

  slide.addText("It doesn’t predict direction. It finds where dealers pin the market.", {
    x: 0.95, y: PH - 0.75, w: 8, h: 0.35, fontFace: FONT_BODY, italic: true, fontSize: 13, color: MUTED,
    isTextBox: true, margin: 0,
  });
}

// ------------------------------------------------------ 2. The problem
{
  const slide = bgSlide();
  kicker(slide, "The problem", 0.9, 0.65, GREEN);
  slide.addText("Over four trading sessions, direction is a coin flip.", {
    x: 0.9, y: 0.98, w: 11.4, h: 1.0, fontFace: FONT_HEAD, bold: true, fontSize: 34, color: WHITE, isTextBox: true, margin: 0,
  });
  slide.addText("Most entrants in this event are building the same thing: an LLM that picks a stock, forms an opinion, and buys a call. That’s a lottery ticket dressed up as a strategy — and judges score P&L, not conviction.", {
    x: 0.9, y: 1.85, w: 6.7, h: 1.7, fontFace: FONT_BODY, fontSize: 15.5, color: "C7CDDB", isTextBox: true, margin: 0, lineSpacingMultiple: 1.35,
  });

  const stats = [
    ["~4", "trading sessions before judging", GREEN],
    ["15 min", "free-feed options delay", AMBER],
    ["0", "reliance on that delayed feed", BLUE],
  ];
  let sy = 3.85;
  stats.forEach(([n, label, color]) => {
    slide.addText(n, { x: 0.9, y: sy, w: 2.4, h: 0.75, fontFace: FONT_MONO, bold: true, fontSize: 34, color, isTextBox: true, margin: 0 });
    slide.addText(label, { x: 3.35, y: sy + 0.12, w: 3.9, h: 0.6, fontFace: FONT_BODY, fontSize: 13, color: MUTED, isTextBox: true, margin: 0, valign: "middle" });
    sy += 0.95;
  });

  card(slide, 8.0, 1.8, 4.45, 4.9);
  slide.addText("WHAT WE BUILT INSTEAD", { x: 8.35, y: 2.1, w: 4, h: 0.3, fontFace: FONT_MONO, fontSize: 11, color: GREEN, charSpacing: 1.5, isTextBox: true, margin: 0 });
  const points = [
    "A strategy that’s direction-agnostic — it trades a regime, not a guess",
    "A primary input (open interest) that updates once a day, immune to the 15-min feed delay",
    "A risk kernel with veto power — not an LLM asked nicely to be careful",
    "Standing down is a real answer, not a failure state",
  ];
  let py = 2.55;
  points.forEach((p) => {
    dot(slide, 8.55, py + 0.13, GREEN, 0.035);
    slide.addText(p, { x: 8.75, y: py, w: 3.5, h: 0.85, fontFace: FONT_BODY, fontSize: 13, color: "D5DAE6", isTextBox: true, margin: 0, lineSpacingMultiple: 1.2 });
    py += 1.02;
  });
  pageNum(slide, 2);
}

// ------------------------------------------------------ 3. The thesis
{
  const slide = bgSlide();
  kicker(slide, "The thesis", 0.9, 0.65, GREEN);
  slide.addText("Dealers hedge. Hedging moves price. Price gets pinned.", {
    x: 0.9, y: 0.98, w: 11.4, h: 1.0, fontFace: FONT_HEAD, bold: true, fontSize: 32, color: WHITE, isTextBox: true, margin: 0,
  });
  slide.addText("Market makers are short the options retail is long. To stay hedged, they buy weakness and sell strength — damping price near the strikes carrying the heaviest open interest.", {
    x: 0.9, y: 1.85, w: 11.2, h: 0.8, fontFace: FONT_BODY, fontSize: 15, color: "C7CDDB", isTextBox: true, margin: 0, lineSpacingMultiple: 1.3,
  });

  const cols = [
    { title: "POSITIVE GAMMA", color: GREEN, body: "Dealers are long gamma. Hedging flow leans against the move — buy dips, sell rips. The tape holds a range.", action: "Sell defined-risk premium around the pin." },
    { title: "NEGATIVE GAMMA", color: RED, body: "Dealers are short gamma. Hedging flow leans with the move — sell into weakness, buy into strength. The tape trends.", action: "Stand down. No trade, not a smaller one." },
  ];
  let cx2 = 0.9;
  cols.forEach((c) => {
    card(slide, cx2, 2.95, 5.65, 3.7);
    slide.addShape("roundRect", { x: cx2 + 0.35, y: 3.3, w: 1.9, h: 0.4, rectRadius: 0.2, fill: { color: BG }, line: { color: c.color, width: 1 } });
    slide.addText(c.title, { x: cx2 + 0.35, y: 3.3, w: 1.9, h: 0.4, fontFace: FONT_MONO, fontSize: 10.5, color: c.color, align: "center", valign: "middle", isTextBox: true, margin: 0, charSpacing: 0.5 });
    slide.addText(c.body, { x: cx2 + 0.35, y: 3.95, w: 5.0, h: 1.5, fontFace: FONT_BODY, fontSize: 13.5, color: "D5DAE6", isTextBox: true, margin: 0, lineSpacingMultiple: 1.3 });
    slide.addShape("line", { x: cx2 + 0.35, y: 5.65, w: 5.0, h: 0, line: { color: BORDER, width: 1 } });
    slide.addText(c.action, { x: cx2 + 0.35, y: 5.8, w: 5.0, h: 0.7, fontFace: FONT_BODY, bold: true, fontSize: 13.5, color: c.color, isTextBox: true, margin: 0, lineSpacingMultiple: 1.2 });
    cx2 += 5.95;
  });
  pageNum(slide, 3);
}

// ------------------------------------------------------ 4. The gamma map
{
  const slide = bgSlide();
  kicker(slide, "The gamma map", 0.9, 0.55, GREEN);
  slide.addText("Real chain. Real flip point. Real pin.", {
    x: 0.9, y: 0.88, w: 11.4, h: 0.75, fontFace: FONT_HEAD, bold: true, fontSize: 30, color: WHITE, isTextBox: true, margin: 0,
  });
  slide.addText("Net dealer gamma per strike, computed as open interest × gamma × 100 × spot² × 1%, then re-priced with Black-Scholes across a swept spot range to interpolate the exact zero crossing.", {
    x: 0.9, y: 1.55, w: 11.2, h: 0.65, fontFace: FONT_BODY, fontSize: 13.5, color: "C7CDDB", isTextBox: true, margin: 0, lineSpacingMultiple: 1.25,
  });

  card(slide, 0.9, 2.35, 8.2, 4.65, { fill: WHITE, line: BORDER });
  slide.addImage({ path: path.join(ASSETS, "gamma-chart-crop.png"), x: 1.1, y: 2.55, w: 7.8, h: 4.29 });

  const legend = [["Damps moves", GREEN], ["Amplifies moves", RED], ["Flip / pin / spot", BLUE]];
  let ly = 2.4;
  card(slide, 9.35, 2.35, 3.1, 1.6, { shadow: false });
  legend.forEach(([label, color], i) => {
    dot(slide, 9.65, 2.65 + i * 0.4, color, 0.05);
    slide.addText(label, { x: 9.85, y: 2.65 + i * 0.4 - 0.15, w: 2.4, h: 0.3, fontFace: FONT_BODY, fontSize: 12, color: "D5DAE6", isTextBox: true, margin: 0, valign: "middle" });
  });

  card(slide, 9.35, 4.15, 3.1, 2.85, { shadow: false });
  slide.addText("2026-08-27  ·  SPY", { x: 9.6, y: 4.4, w: 2.6, h: 0.3, fontFace: FONT_MONO, fontSize: 11, color: MUTED, isTextBox: true, margin: 0 });
  const rows = [["Spot", "772.23"], ["Flip", "768.83"], ["Pin", "780.00"], ["Regime", "POSITIVE"]];
  let ry = 4.8;
  rows.forEach(([k, v]) => {
    slide.addText(k, { x: 9.6, y: ry, w: 1.3, h: 0.35, fontFace: FONT_BODY, fontSize: 12.5, color: MUTED, isTextBox: true, margin: 0, valign: "middle" });
    slide.addText(v, { x: 10.9, y: ry, w: 1.35, h: 0.35, fontFace: FONT_MONO, bold: true, fontSize: 13, color: k === "Regime" ? GREEN : TEXT, align: "right", isTextBox: true, margin: 0, valign: "middle" });
    ry += 0.5;
  });
  pageNum(slide, 4);
}

// ------------------------------------------------------ 5. Decision pipeline
{
  const slide = bgSlide();
  kicker(slide, "How it decides", 0.9, 0.65, GREEN);
  slide.addText("Five stages. The model gets exactly one of them.", {
    x: 0.9, y: 0.98, w: 11.4, h: 0.8, fontFace: FONT_HEAD, bold: true, fontSize: 32, color: WHITE, isTextBox: true, margin: 0,
  });

  const stages = [
    ["01", "GAMMA MAP", "Deterministic. Finds the flip and the pin from live open interest.", BLUE],
    ["02", "PROPOSAL", "Deterministic. Regime → iron condor around the pin, or stand down.", BLUE],
    ["03", "AI ADVISOR", "The model’s only seat: abstain, or shrink size. Never grow it.", GREEN],
    ["04", "RISK KERNEL", "12 deterministic gates. Any one can veto on its own.", AMBER],
    ["05", "ORDER", "Alpaca mleg order, defined risk on both sides, or nothing sent.", RED],
  ];
  const startX = 0.9, gap = 0.28, w = (11.5 - gap * 4) / 5;
  let sx = startX;
  stages.forEach(([n, title, body, color], i) => {
    card(slide, sx, 2.1, w, 4.2);
    slide.addText(n, { x: sx + 0.18, y: 2.3, w: w - 0.36, h: 0.5, fontFace: FONT_MONO, bold: true, fontSize: 20, color, isTextBox: true, margin: 0 });
    slide.addShape("ellipse", { x: sx + w - 0.5, y: 2.35, w: 0.14, h: 0.14, fill: { color }, line: { type: "none" } });
    slide.addText(title, { x: sx + 0.18, y: 2.85, w: w - 0.36, h: 0.55, fontFace: FONT_HEAD, bold: true, fontSize: 13.5, color: WHITE, isTextBox: true, margin: 0 });
    slide.addText(body, { x: sx + 0.18, y: 3.4, w: w - 0.36, h: 2.6, fontFace: FONT_BODY, fontSize: 11, color: "B9C0D2", isTextBox: true, margin: 0, lineSpacingMultiple: 1.28 });
    if (i < stages.length - 1) {
      slide.addText("→", { x: sx + w - 0.02, y: 2.15, w: gap + 0.04, h: 0.5, fontFace: FONT_BODY, fontSize: 16, color: MUTED, align: "center", isTextBox: true, margin: 0 });
    }
    sx += w + gap;
  });

  card(slide, 0.9, 6.55, 11.5, 0.6, { shadow: false, fill: "0F1C13", line: GREEN });
  slide.addText("Exits run before entries every cycle — closing frees risk budget the gates would otherwise refuse.", {
    x: 1.15, y: 6.55, w: 11, h: 0.6, fontFace: FONT_BODY, italic: true, fontSize: 12.5, color: "9FE6AC", isTextBox: true, margin: 0, valign: "middle",
  });
  pageNum(slide, 5);
}

// ------------------------------------------------------ 6. AI layer
{
  const slide = bgSlide();
  kicker(slide, "The AI layer", 0.9, 0.65, GREEN);
  slide.addText("The model can only make a trade smaller. Never bigger.", {
    x: 0.9, y: 0.98, w: 11.4, h: 0.85, fontFace: FONT_HEAD, bold: true, fontSize: 30, color: WHITE, isTextBox: true, margin: 0,
  });
  slide.addText("Its entire action space: abstain, or a conviction dial in [0, 1] that scales position size. It cannot choose strikes, move an expiration, or change the structure — and the clamp is enforced twice, schema and code.", {
    x: 0.9, y: 1.85, w: 6.7, h: 1.35, fontFace: FONT_BODY, fontSize: 14.5, color: "C7CDDB", isTextBox: true, margin: 0, lineSpacingMultiple: 1.35,
  });

  slide.addText("“An LLM asked to be careful is not a risk control. A gate that rejects the order is.”", {
    x: 0.9, y: 3.3, w: 6.7, h: 1.0, fontFace: FONT_HEAD, italic: true, fontSize: 16, color: GREEN, isTextBox: true, margin: 0, lineSpacingMultiple: 1.3,
  });

  slide.addText("If the model is unreachable, slow, or malformed, the desk trades deterministically and logs that it did — verified live against a genuine API failure.", {
    x: 0.9, y: 4.55, w: 6.7, h: 1.0, fontFace: FONT_BODY, fontSize: 13, color: MUTED, isTextBox: true, margin: 0, lineSpacingMultiple: 1.3,
  });

  card(slide, 7.95, 1.85, 4.5, 4.9, { fill: "0D1116" });
  slide.addText("LIVE EXAMPLE  ·  QQQ", { x: 8.3, y: 2.15, w: 4, h: 0.3, fontFace: FONT_MONO, fontSize: 11, color: BLUE, charSpacing: 1.5, isTextBox: true, margin: 0 });

  slide.addText("Deterministic size", { x: 8.3, y: 2.65, w: 2.2, h: 0.35, fontFace: FONT_BODY, fontSize: 12.5, color: MUTED, isTextBox: true, margin: 0 });
  slide.addText("2 contracts", { x: 10.55, y: 2.65, w: 1.75, h: 0.35, fontFace: FONT_MONO, bold: true, fontSize: 13, color: TEXT, align: "right", isTextBox: true, margin: 0 });
  slide.addText("Advisor stance", { x: 8.3, y: 3.05, w: 2.2, h: 0.35, fontFace: FONT_BODY, fontSize: 12.5, color: MUTED, isTextBox: true, margin: 0 });
  slide.addText("reduce", { x: 10.55, y: 3.05, w: 1.75, h: 0.35, fontFace: FONT_MONO, bold: true, fontSize: 13, color: AMBER, align: "right", isTextBox: true, margin: 0 });
  slide.addText("Conviction", { x: 8.3, y: 3.45, w: 2.2, h: 0.35, fontFace: FONT_BODY, fontSize: 12.5, color: MUTED, isTextBox: true, margin: 0 });
  slide.addText("0.60", { x: 10.55, y: 3.45, w: 1.75, h: 0.35, fontFace: FONT_MONO, bold: true, fontSize: 13, color: AMBER, align: "right", isTextBox: true, margin: 0 });
  slide.addShape("line", { x: 8.3, y: 3.95, w: 3.9, h: 0, line: { color: BORDER, width: 1 } });
  slide.addText("Final size", { x: 8.3, y: 4.1, w: 2.2, h: 0.4, fontFace: FONT_BODY, bold: true, fontSize: 13.5, color: TEXT, isTextBox: true, margin: 0 });
  slide.addText("1 contract", { x: 10.4, y: 4.05, w: 1.9, h: 0.5, fontFace: FONT_MONO, bold: true, fontSize: 18, color: GREEN, align: "right", isTextBox: true, margin: 0 });

  slide.addText("ADVISOR RATIONALE (LOGGED, VERBATIM)", { x: 8.3, y: 4.85, w: 4, h: 0.3, fontFace: FONT_MONO, fontSize: 9.5, color: MUTED, charSpacing: 1, isTextBox: true, margin: 0 });
  slide.addText("“The short strikes are ~2% away from spot... open interest is healthy on all legs... credit is modest and the short call is near the pin.”", {
    x: 8.3, y: 5.15, w: 3.9, h: 1.5, fontFace: FONT_BODY, italic: true, fontSize: 11.5, color: "B9C0D2", isTextBox: true, margin: 0, lineSpacingMultiple: 1.3,
  });
  pageNum(slide, 6);
}

// ------------------------------------------------------ 7. Risk kernel
{
  const slide = bgSlide();
  kicker(slide, "The risk kernel", 0.9, 0.6, GREEN);
  slide.addText("Twelve gates. Any one can veto. All twelve always run.", {
    x: 0.9, y: 0.92, w: 11.4, h: 0.75, fontFace: FONT_HEAD, bold: true, fontSize: 28, color: WHITE, isTextBox: true, margin: 0,
  });
  slide.addText("Gates don’t short-circuit, so the journal shows how badly a trade failed — not just that it did.", {
    x: 0.9, y: 1.55, w: 11.2, h: 0.4, fontFace: FONT_BODY, fontSize: 13, color: MUTED, isTextBox: true, margin: 0,
  });

  const gates = [
    ["sanity", "structure or credit is invalid"], ["regime", "not in positive gamma"],
    ["flip_margin", "spot within 0.25% of the flip"], ["defined_risk", "any uncovered short leg"],
    ["duplicate", "same underlying + expiry held"], ["tenor", "outside 5–12 DTE"],
    ["data_freshness", "expiration already passed"], ["credit_quality", "credit < 15% of width"],
    ["liquidity", "OI < 250 or spread > 25%"], ["position_size", "> 1% NAV in one trade"],
    ["portfolio_risk", "> 6% NAV across the book"], ["concentration", "> 2 positions per name"],
  ];
  // Rows sized to fill the vertical space down to the callout — the first
  // pass left a bare gap here because card height didn't account for it.
  const gw = (11.5 - 0.24 * 3) / 4, gh = 1.22, grow = gh + 0.22;
  let gxx = 0.9, gyy = 2.05;
  gates.forEach(([name, desc], i) => {
    const found = name === "duplicate" || name === "flip_margin";
    card(slide, gxx, gyy, gw, gh, { fill: found ? "17130A" : SURFACE, line: found ? AMBER : BORDER, shadow: false });
    dot(slide, gxx + 0.26, gyy + 0.3, found ? AMBER : GREEN, 0.04);
    slide.addText(name, { x: gxx + 0.44, y: gyy + 0.14, w: gw - 0.6, h: 0.34, fontFace: FONT_MONO, bold: true, fontSize: 13, color: found ? AMBER : TEXT, isTextBox: true, margin: 0 });
    slide.addText(desc, { x: gxx + 0.26, y: gyy + 0.58, w: gw - 0.5, h: 0.58, fontFace: FONT_BODY, fontSize: 11, color: "AEB6C9", isTextBox: true, margin: 0, lineSpacingMultiple: 1.2 });
    gxx += gw + 0.24;
    if ((i + 1) % 4 === 0) { gxx = 0.9; gyy += grow; }
  });

  slide.addText("●  found live: the desk doubled its own position, then read a knife-edge regime as decided", {
    x: 0.9, y: gyy + 0.12, w: 11.4, h: 0.35, fontFace: FONT_BODY, italic: true, fontSize: 11.5, color: AMBER, isTextBox: true, margin: 0,
  });
  pageNum(slide, 7);
}

// ------------------------------------------------------ 8. Alpaca infra
{
  const slide = bgSlide();
  kicker(slide, "Alpaca infrastructure", 0.9, 0.65, GREEN);
  slide.addText("Trading API, Market Data API, and the official CLI — not REST alone.", {
    x: 0.9, y: 0.98, w: 11.4, h: 0.85, fontFace: FONT_HEAD, bold: true, fontSize: 27, color: WHITE, isTextBox: true, margin: 0,
  });

  const items = [
    ["TRADING API", BLUE, "Account state, option-contract metadata — open interest lives here, not on the market-data snapshot — and mleg order construction. Verified live: a condor filled better than its limit, both open and close."],
    ["MARKET DATA API", GREEN, "Option snapshots — greeks, IV, quotes — joined against Trading-API contracts by symbol to build the gamma map. The 15-min-delayed free feed never binds this strategy."],
    ["OFFICIAL CLI", AMBER, "alpaca position list is the authoritative source for reconciliation every cycle — a separate process, separate auth, separate connection. A REST client mid-outage can’t quietly agree with itself."],
  ];
  let ix = 0.9;
  const iw = (11.5 - 0.3 * 2) / 3;
  items.forEach(([title, color, body]) => {
    card(slide, ix, 2.15, iw, 4.3);
    slide.addShape("roundRect", { x: ix + 0.3, y: 2.5, w: 0.55, h: 0.55, rectRadius: 0.1, fill: { color: BG }, line: { color, width: 1.5 } });
    dot(slide, ix + 0.575, 2.775, color, 0.07);
    slide.addText(title, { x: ix + 0.3, y: 3.25, w: iw - 0.6, h: 0.45, fontFace: FONT_HEAD, bold: true, fontSize: 15, color: WHITE, isTextBox: true, margin: 0 });
    slide.addText(body, { x: ix + 0.3, y: 3.75, w: iw - 0.6, h: 2.5, fontFace: FONT_BODY, fontSize: 12, color: "B9C0D2", isTextBox: true, margin: 0, lineSpacingMultiple: 1.3 });
    ix += iw + 0.3;
  });

  card(slide, 0.9, 6.65, 11.5, 0.6, { shadow: false, fill: "0D1721", line: BLUE });
  slide.addText("Auth by environment variable, deliberately — alpaca profile login opens a browser, which a scheduled loop can’t do.", {
    x: 1.15, y: 6.65, w: 11, h: 0.6, fontFace: FONT_BODY, italic: true, fontSize: 12, color: "AFD4FF", isTextBox: true, margin: 0, valign: "middle",
  });
  pageNum(slide, 8);
}

// ------------------------------------------------------ 9. Proof it works
{
  const slide = bgSlide();
  kicker(slide, "Proof it works", 0.9, 0.65, GREEN);
  slide.addText("It traded autonomously. We verified every step.", {
    x: 0.9, y: 0.98, w: 11.4, h: 0.85, fontFace: FONT_HEAD, bold: true, fontSize: 30, color: WHITE, isTextBox: true, margin: 0,
  });
  slide.addText("A full four-leg QQQ iron condor, opened and closed on paper with zero human intervention — cross-checked through two independent paths that had to agree.", {
    x: 0.9, y: 1.85, w: 11.2, h: 0.6, fontFace: FONT_BODY, fontSize: 14, color: "C7CDDB", isTextBox: true, margin: 0, lineSpacingMultiple: 1.3,
  });

  const steps = [
    ["OPEN", "limit -1.19", "filled -1.23", GREEN, "Better than the limit — confirms Alpaca’s negative-for-credit convention"],
    ["VERIFY", "REST client", "Alpaca CLI", BLUE, "Two independent processes, separate auth — both agreed: 4 legs held"],
    ["CLOSE", "limit +1.46", "filled +1.42", GREEN, "Also better than the limit; book returned to flat"],
    ["RESULT", "entry $1.32", "exit $1.42", AMBER, "−$10 round trip — the bid/ask drag the exit model predicts"],
  ];
  const sw = (11.5 - 0.24 * 3) / 4;
  let stx = 0.9;
  steps.forEach(([label, a, b, color, note]) => {
    card(slide, stx, 2.75, sw, 3.6);
    slide.addText(label, { x: stx + 0.2, y: 2.95, w: sw - 0.4, h: 0.3, fontFace: FONT_MONO, fontSize: 11, color, charSpacing: 1, isTextBox: true, margin: 0 });
    slide.addText(a, { x: stx + 0.2, y: 3.35, w: sw - 0.4, h: 0.35, fontFace: FONT_MONO, fontSize: 13, color: MUTED, isTextBox: true, margin: 0 });
    slide.addText(b, { x: stx + 0.2, y: 3.68, w: sw - 0.4, h: 0.45, fontFace: FONT_MONO, bold: true, fontSize: 17, color: TEXT, isTextBox: true, margin: 0 });
    slide.addShape("line", { x: stx + 0.2, y: 4.35, w: sw - 0.4, h: 0, line: { color: BORDER, width: 1 } });
    slide.addText(note, { x: stx + 0.2, y: 4.5, w: sw - 0.4, h: 1.7, fontFace: FONT_BODY, fontSize: 10.5, color: "AEB6C9", isTextBox: true, margin: 0, lineSpacingMultiple: 1.25 });
    stx += sw + 0.24;
  });

  slide.addText("Account PA36VRS31NZ5 (dev)  ·  order ids logged  ·  fills confirmed via alpaca.exe position list and REST get_all_positions()", {
    x: 0.9, y: 6.7, w: 11.4, h: 0.35, fontFace: FONT_MONO, fontSize: 10.5, color: MUTED, isTextBox: true, margin: 0,
  });
  pageNum(slide, 9);
}

// ------------------------------------------------------ 10. Dashboard
{
  const slide = bgSlide();
  kicker(slide, "The demo", 0.9, 0.55, GREEN);
  slide.addText("Same numbers, same code path — just a live view.", {
    x: 0.9, y: 0.87, w: 11.4, h: 0.7, fontFace: FONT_HEAD, bold: true, fontSize: 27, color: WHITE, isTextBox: true, margin: 0,
  });
  slide.addText("The dashboard has no trading logic of its own. Every figure on screen calls straight into the same gamma, strategy, risk, and advisor modules the agent loop runs — it cannot drift from what the desk actually does.", {
    x: 0.9, y: 1.5, w: 11.2, h: 0.55, fontFace: FONT_BODY, fontSize: 12.5, color: "C7CDDB", isTextBox: true, margin: 0, lineSpacingMultiple: 1.25,
  });

  // Screenshot is 1600x1000 (1.6:1). Sized by the *height* budget down to the
  // page number, not by slide width — the first pass matched width instead
  // and the image ran 1.8in past the bottom of both the card and the slide.
  const shotAspect = 1600 / 1000;
  const shotH = 4.55, shotW = shotH * shotAspect;
  const cardW = shotW + 0.2, cardH = shotH + 0.2;
  const cardX = (PW - cardW) / 2, cardY = 2.15;
  card(slide, cardX, cardY, cardW, cardH, { fill: WHITE, line: BORDER });
  slide.addImage({ path: path.join(ASSETS, "dashboard-screenshot.png"), x: cardX + 0.1, y: cardY + 0.1, w: shotW, h: shotH });
  pageNum(slide, 10);
}

// ------------------------------------------------------ 11. Status / close
{
  const slide = bgSlide();
  slide.addShape("ellipse", { x: -1.5, y: 4.5, w: 6, h: 6, fill: { color: GREEN, transparency: 93 }, line: { type: "none" } });

  kicker(slide, "Where things stand", 0.9, 0.75, GREEN);
  slide.addText("Ready for the live window.", {
    x: 0.9, y: 1.08, w: 11.4, h: 0.85, fontFace: FONT_HEAD, bold: true, fontSize: 34, color: WHITE, isTextBox: true, margin: 0,
  });

  const status = [
    ["Competition account", "PA3HAQRS59A5", "verified $100,000.00, zero prior orders", GREEN],
    ["Trading window", "Mon 31 Aug – Thu 3 Sep", "book flattens before Fri judging opens", BLUE],
    ["Test coverage", "183 tests", "clamp, gates, exits, orders, CLI fallback", GREEN],
    ["Data history", "recording daily", "open interest can’t be backfilled once missed", AMBER],
  ];
  let sy2 = 2.25;
  status.forEach(([label, val, note, color]) => {
    dot(slide, 1.05, sy2 + 0.22, color, 0.05);
    slide.addText(label, { x: 1.3, y: sy2, w: 3.1, h: 0.45, fontFace: FONT_BODY, fontSize: 13, color: MUTED, isTextBox: true, margin: 0, valign: "middle" });
    slide.addText(val, { x: 4.5, y: sy2, w: 3.6, h: 0.45, fontFace: FONT_MONO, bold: true, fontSize: 14, color: TEXT, isTextBox: true, margin: 0, valign: "middle" });
    slide.addText(note, { x: 8.2, y: sy2, w: 4.2, h: 0.45, fontFace: FONT_BODY, italic: true, fontSize: 11, color: "8B93A7", isTextBox: true, margin: 0, valign: "middle" });
    sy2 += 0.65;
  });

  slide.addShape("line", { x: 0.9, y: 5.35, w: 11.5, h: 0, line: { color: BORDER, width: 1 } });
  slide.addText("Pin Desk", { x: 0.9, y: 5.6, w: 5, h: 0.6, fontFace: FONT_HEAD, bold: true, fontSize: 24, color: WHITE, isTextBox: true, margin: 0 });
  slide.addText("Team Gasbin  ·  Alpaca AI Trading Agents Hackathon 2026", { x: 0.9, y: 6.2, w: 7, h: 0.4, fontFace: FONT_MONO, fontSize: 12, color: MUTED, isTextBox: true, margin: 0 });
  pageNum(slide, 11);
}

pres.writeFile({ fileName: path.join(ASSETS, "Pin-Desk-Deck.pptx") }).then(() => {
  console.log("written: assets/Pin-Desk-Deck.pptx");
});
