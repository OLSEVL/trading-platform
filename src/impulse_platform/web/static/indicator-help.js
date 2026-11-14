/**
 * Справка по индикаторам Impulse: большое окно-инструкция по «?» + учебные SVG.
 * Каталог: /static/indicator-help-catalog.json (свой текст, не копия platform).
 * Алгоритмы расчёта индикаторов здесь не меняются.
 */
(function (global) {
  "use strict";

  let catalog = null;
  let loading = null;
  let helpEl = null;

  /** Версия каталога — поднимайте вместе с JSON, чтобы сбросить кэш браузера. */
  const CATALOG_VER = "help2";

  function svgFrame(inner, w, h) {
    w = w || 360;
    h = h || 180;
    return (
      `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" class="ind-help-svg" role="img">` +
      `<rect width="${w}" height="${h}" fill="#0b0e11"/>` +
      inner +
      `</svg>`
    );
  }

  function candles(points) {
    return points
      .map((p) => {
        const up = p.c >= p.o;
        const color = up ? "#0ecb81" : "#f6465d";
        const bodyTop = Math.min(p.o, p.c);
        const bodyH = Math.max(2, Math.abs(p.c - p.o));
        return (
          `<line x1="${p.x}" y1="${p.h}" x2="${p.x}" y2="${p.l}" stroke="${color}" stroke-width="1.5"/>` +
          `<rect x="${p.x - 4}" y="${bodyTop}" width="8" height="${bodyH}" fill="${color}" rx="1"/>`
        );
      })
      .join("");
  }

  /** Учебные схемы Impulse (типы совпадают с diagrams[].type в JSON). */
  const DIAGRAMS = {
    oscillator() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Отдельная шкала: линия импульса 0…100</text>` +
          `<rect x="24" y="32" width="312" height="110" rx="4" fill="#12161c" stroke="#2b3139"/>` +
          `<path d="M24 52 H336" stroke="#f6465d" stroke-width="1" stroke-dasharray="3 3"/>` +
          `<path d="M24 122 H336" stroke="#0ecb81" stroke-width="1" stroke-dasharray="3 3"/>` +
          `<text x="280" y="48" fill="#f6465d" font-size="11">перекупленность</text>` +
          `<text x="280" y="136" fill="#0ecb81" font-size="11">перепроданность</text>` +
          `<path d="M36 110 C80 115, 120 85, 160 58 S220 42, 270 68 S310 110, 330 120" fill="none" stroke="#f0b90b" stroke-width="2.5"/>` +
          `<circle cx="160" cy="58" r="4" fill="#f0b90b"/>` +
          `<text x="28" y="168" fill="#eaecef" font-size="12">у верхней зоны чаще ждут ослабление роста</text>`
      );
    },
    histogram() {
      const bars = [
        [48, 40, "#0ecb81"],
        [84, 24, "#0ecb81"],
        [120, 12, "#0ecb81"],
        [156, -16, "#f6465d"],
        [192, -32, "#f6465d"],
        [228, -14, "#f6465d"],
        [264, 10, "#0ecb81"],
        [300, 28, "#0ecb81"],
        [330, 36, "#0ecb81"],
      ];
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Столбики: сила вверх и вниз относительно нуля</text>` +
          `<path d="M24 100 H336" stroke="#2b3139" stroke-width="1"/>` +
          bars
            .map(([x, h, c]) =>
              h >= 0
                ? `<rect x="${x - 9}" y="${100 - h}" width="18" height="${h}" fill="${c}" rx="1"/>`
                : `<rect x="${x - 9}" y="100" width="18" height="${-h}" fill="${c}" rx="1"/>`
            )
            .join("") +
          `<text x="48" y="168" fill="#0ecb81" font-size="12">зелёные ↑ рост импульса</text>` +
          `<text x="210" y="168" fill="#f6465d" font-size="12">красные ↓ ослабление</text>`
      );
    },
    ma_trend() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Скользящая средняя следует за ценой</text>` +
          `<path d="M36 132 C100 118, 150 95, 210 68 S290 40, 340 32" fill="none" stroke="#2962ff" stroke-width="2.5"/>` +
          candles([
            { x: 60, o: 128, c: 114, h: 108, l: 134 },
            { x: 110, o: 118, c: 100, h: 94, l: 126 },
            { x: 160, o: 104, c: 86, h: 80, l: 112 },
            { x: 210, o: 88, c: 70, h: 64, l: 96 },
            { x: 260, o: 72, c: 54, h: 48, l: 80 },
            { x: 310, o: 56, c: 42, h: 36, l: 64 },
          ]) +
          `<text x="230" y="58" fill="#2962ff" font-size="11">средняя</text>` +
          `<text x="28" y="168" fill="#0ecb81" font-size="12">цена выше средней → чаще смотрят вверх</text>`
      );
    },
    channel_bounce() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Канал: пол, середина и потолок</text>` +
          `<path d="M24 55 H336" stroke="#2962ff" stroke-width="1.5" stroke-dasharray="4 3"/>` +
          `<path d="M24 90 H336" stroke="#848e9c" stroke-width="1.5"/>` +
          `<path d="M24 125 H336" stroke="#2962ff" stroke-width="1.5" stroke-dasharray="4 3"/>` +
          candles([
            { x: 55, o: 88, c: 76, h: 70, l: 96 },
            { x: 100, o: 78, c: 98, h: 70, l: 106 },
            { x: 145, o: 96, c: 112, h: 90, l: 120 },
            { x: 190, o: 108, c: 118, h: 102, l: 124 },
            { x: 235, o: 114, c: 98, h: 94, l: 120 },
            { x: 280, o: 100, c: 80, h: 74, l: 108 },
          ]) +
          `<text x="170" y="168" fill="#f0b90b" font-size="12">отскок от нижней границы ↑</text>`
      );
    },
    squeeze() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Сжатие канала → затем рывок</text>` +
          `<path d="M24 80 C100 86, 160 88, 190 86 S260 60, 340 36" fill="none" stroke="#2962ff" stroke-width="1.5"/>` +
          `<path d="M24 112 C100 106, 160 104, 190 106 S260 132, 340 156" fill="none" stroke="#2962ff" stroke-width="1.5"/>` +
          candles([
            { x: 70, o: 98, c: 94, h: 88, l: 104 },
            { x: 115, o: 96, c: 100, h: 90, l: 106 },
            { x: 160, o: 98, c: 96, h: 90, l: 104 },
            { x: 215, o: 94, c: 64, h: 56, l: 100 },
            { x: 270, o: 66, c: 44, h: 36, l: 74 },
            { x: 315, o: 46, c: 30, h: 24, l: 54 },
          ]) +
          `<text x="80" y="168" fill="#848e9c" font-size="12">тишина</text>` +
          `<text x="230" y="168" fill="#f0b90b" font-size="12">импульс →</text>`
      );
    },
    trailing() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Трейлинг: точки/линия под или над ценой</text>` +
          candles([
            { x: 50, o: 120, c: 104, h: 96, l: 128 },
            { x: 100, o: 108, c: 90, h: 82, l: 116 },
            { x: 150, o: 92, c: 74, h: 66, l: 100 },
            { x: 200, o: 76, c: 60, h: 52, l: 86 },
            { x: 250, o: 62, c: 86, h: 56, l: 94 },
            { x: 300, o: 84, c: 108, h: 76, l: 116 },
          ]) +
          `<circle cx="50" cy="134" r="3.5" fill="#0ecb81"/><circle cx="100" cy="124" r="3.5" fill="#0ecb81"/>` +
          `<circle cx="150" cy="112" r="3.5" fill="#0ecb81"/><circle cx="200" cy="98" r="3.5" fill="#0ecb81"/>` +
          `<circle cx="250" cy="52" r="3.5" fill="#f6465d"/><circle cx="300" cy="62" r="3.5" fill="#f6465d"/>` +
          `<text x="28" y="168" fill="#0ecb81" font-size="12">под ценой = рост</text>` +
          `<text x="190" y="168" fill="#f6465d" font-size="12">над ценой = падение</text>`
      );
    },
    zigzag() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Ломаная по значимым вершинам и низинам</text>` +
          `<path d="M44 122 L105 52 L170 114 L235 44 L320 98" fill="none" stroke="#f0b90b" stroke-width="2.5"/>` +
          `<circle cx="44" cy="122" r="4" fill="#f6465d"/><circle cx="105" cy="52" r="4" fill="#0ecb81"/>` +
          `<circle cx="170" cy="114" r="4" fill="#f6465d"/><circle cx="235" cy="44" r="4" fill="#0ecb81"/>` +
          `<circle cx="320" cy="98" r="4" fill="#f6465d"/>` +
          `<text x="28" y="168" fill="#848e9c" font-size="12">структура свингов без мелкой «пилы»</text>`
      );
    },
    levels() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Горизонтальные уровни: пол и потолок</text>` +
          `<path d="M24 58 H336" stroke="#f6465d" stroke-width="1.5"/>` +
          `<path d="M24 126 H336" stroke="#0ecb81" stroke-width="1.5"/>` +
          `<text x="268" y="52" fill="#f6465d" font-size="11">сопротивление</text>` +
          `<text x="278" y="142" fill="#0ecb81" font-size="11">поддержка</text>` +
          candles([
            { x: 70, o: 100, c: 86, h: 78, l: 110 },
            { x: 125, o: 88, c: 68, h: 58, l: 98 },
            { x: 180, o: 70, c: 84, h: 62, l: 94 },
            { x: 235, o: 82, c: 102, h: 74, l: 110 },
            { x: 290, o: 100, c: 90, h: 80, l: 112 },
          ]) +
          `<text x="40" y="168" fill="#f0b90b" font-size="12">у пола чаще отскок вверх, у потолка — вниз</text>`
      );
    },
    volatility() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Линия «ширины» рынка (не направление)</text>` +
          `<rect x="24" y="32" width="312" height="110" rx="4" fill="#12161c" stroke="#2b3139"/>` +
          `<path d="M36 118 C90 112, 140 95, 185 60 S260 44, 320 55" fill="none" stroke="#ff6d00" stroke-width="2.5"/>` +
          `<text x="36" y="168" fill="#ff6d00" font-size="12">рост линии = рынок шумнее, бары шире</text>`
      );
    },
    cloud() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Облако: зона, где тренд обычно сильнее</text>` +
          `<path d="M44 118 C110 105, 165 78, 230 60 S310 48, 340 44 L340 128 C280 118, 210 132, 145 138 S70 134, 44 132 Z" fill="#2962ff" fill-opacity="0.22" stroke="#2962ff"/>` +
          candles([
            { x: 90, o: 132, c: 118, h: 110, l: 140 },
            { x: 145, o: 120, c: 96, h: 88, l: 128 },
            { x: 200, o: 98, c: 74, h: 64, l: 108 },
            { x: 255, o: 78, c: 52, h: 44, l: 88 },
            { x: 305, o: 56, c: 40, h: 32, l: 66 },
          ]) +
          `<text x="36" y="168" fill="#eaecef" font-size="12">цена над облаком → чаще смотрят вверх</text>`
      );
    },
    order_block() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">Цветная зона = область интереса крупного потока</text>` +
          `<rect x="85" y="80" width="110" height="38" fill="#0ecb81" fill-opacity="0.25" stroke="#0ecb81"/>` +
          `<text x="100" y="103" fill="#0ecb81" font-size="11">зона спроса</text>` +
          candles([
            { x: 50, o: 112, c: 98, h: 90, l: 120 },
            { x: 118, o: 100, c: 78, h: 70, l: 110 },
            { x: 162, o: 80, c: 58, h: 50, l: 90 },
            { x: 210, o: 60, c: 48, h: 42, l: 70 },
            { x: 258, o: 52, c: 74, h: 46, l: 84 },
            { x: 306, o: 72, c: 92, h: 66, l: 100 },
          ]) +
          `<text x="140" y="168" fill="#f0b90b" font-size="12">возврат в зону и отскок</text>`
      );
    },
    fvg_gap() {
      return svgFrame(
        `<text x="14" y="20" fill="#848e9c" font-size="12">«Дыра» между свечами после рывка (FVG)</text>` +
          candles([
            { x: 80, o: 124, c: 110, h: 102, l: 132 },
            { x: 160, o: 74, c: 52, h: 42, l: 84 },
            { x: 240, o: 56, c: 42, h: 34, l: 66 },
          ]) +
          `<rect x="100" y="86" width="80" height="20" fill="#9c27b0" fill-opacity="0.3" stroke="#9c27b0" stroke-dasharray="3 2"/>` +
          `<text x="118" y="100" fill="#e1bee7" font-size="11">FVG</text>` +
          `<text x="48" y="168" fill="#f0b90b" font-size="12">позже цена часто заходит закрыть гэп</text>`
      );
    },
  };

  function fillList(ul, items) {
    ul.innerHTML = "";
    (items || []).forEach((text, idx) => {
      const li = document.createElement("li");
      li.textContent = text;
      if (ul.dataset.numbered === "1") {
        li.dataset.step = String(idx + 1);
      }
      ul.appendChild(li);
    });
  }

  function setText(sel, text) {
    const el = helpEl.querySelector(sel);
    if (el) el.textContent = text || "";
  }

  function setSectionVisible(secId, on) {
    const el = helpEl.querySelector(secId);
    if (el) el.hidden = !on;
  }

  function ensureHelpModal() {
    if (helpEl) return helpEl;
    const wrap = document.createElement("div");
    wrap.id = "ind-help-modal";
    wrap.className = "ind-help-modal";
    wrap.hidden = true;
    // Большое окно-инструкция: отдельные блоки «что / зачем / шаги / чтение / сигналы / схемы / примеры / советы»
    wrap.innerHTML = `
      <div class="ind-help-backdrop" data-help-close></div>
      <div class="ind-help-dialog" role="dialog" aria-modal="true" aria-labelledby="ind-help-title">
        <header class="ind-help-head">
          <div class="ind-help-head-text">
            <p class="ind-help-kicker">Инструкция для новичка</p>
            <p class="ind-help-group" id="ind-help-group"></p>
            <h2 id="ind-help-title">Справка</h2>
            <p class="ind-help-lead" id="ind-help-lead"></p>
          </div>
          <button type="button" class="ind-help-x" data-help-close title="Закрыть" aria-label="Закрыть">×</button>
        </header>
        <div class="ind-help-body">
          <nav class="ind-help-toc" aria-label="Содержание инструкции">
            <a href="#ind-help-sec-what">Что это</a>
            <a href="#ind-help-sec-why">Зачем</a>
            <a href="#ind-help-sec-steps">Как работает</a>
            <a href="#ind-help-sec-read">Как читать</a>
            <a href="#ind-help-sec-signals">Сигналы</a>
            <a href="#ind-help-sec-diagrams">Схемы</a>
            <a href="#ind-help-sec-examples">Примеры</a>
            <a href="#ind-help-sec-tips">Советы</a>
          </nav>

          <section class="ind-help-sec" id="ind-help-sec-what">
            <h3>1. Что это — простыми словами</h3>
            <p id="ind-help-what"></p>
          </section>

          <section class="ind-help-sec" id="ind-help-sec-why">
            <h3>2. Зачем он нужен</h3>
            <p id="ind-help-why"></p>
          </section>

          <section class="ind-help-sec" id="ind-help-sec-steps">
            <h3>3. Как он работает — по шагам</h3>
            <ol class="ind-help-steps" id="ind-help-steps" data-numbered="1"></ol>
          </section>

          <section class="ind-help-sec" id="ind-help-sec-read">
            <h3>4. Как читать значения на графике</h3>
            <ul id="ind-help-read"></ul>
          </section>

          <section class="ind-help-sec" id="ind-help-sec-signals">
            <h3>5. Типичные сигналы</h3>
            <ul id="ind-help-signals"></ul>
          </section>

          <section class="ind-help-sec" id="ind-help-sec-diagrams" hidden>
            <h3>6. SVG-схемы: как это выглядит</h3>
            <div class="ind-help-diagrams" id="ind-help-diagrams"></div>
          </section>

          <section class="ind-help-sec" id="ind-help-sec-examples">
            <h3>7. Примеры с рынка</h3>
            <ul id="ind-help-examples"></ul>
          </section>

          <section class="ind-help-sec" id="ind-help-sec-tips">
            <h3>8. Важно не перепутать</h3>
            <ul id="ind-help-tips"></ul>
          </section>

          <p class="ind-help-footnote">
            Это учебная инструкция Impulse. Она не меняет алгоритм расчёта индикатора и не является торговой рекомендацией.
          </p>
        </div>
      </div>`;
    document.body.appendChild(wrap);
    wrap.querySelectorAll("[data-help-close]").forEach((el) => {
      el.addEventListener("click", closeHelp);
    });
    // Якорная навигация внутри модалки: скролл к секции без ухода со страницы
    wrap.querySelectorAll(".ind-help-toc a").forEach((a) => {
      a.addEventListener("click", (e) => {
        e.preventDefault();
        const id = a.getAttribute("href");
        const target = id ? wrap.querySelector(id) : null;
        if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && helpEl && !helpEl.hidden) closeHelp();
    });
    helpEl = wrap;
    return wrap;
  }

  function renderDiagrams(diagrams) {
    const wrap = helpEl.querySelector("#ind-help-sec-diagrams");
    const box = helpEl.querySelector("#ind-help-diagrams");
    box.innerHTML = "";
    const list = Array.isArray(diagrams) ? diagrams : [];
    if (!list.length) {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;
    list.forEach((d) => {
      const type = (d && d.type) || "";
      const caption = (d && d.caption) || "";
      const factory = DIAGRAMS[type];
      const fig = document.createElement("figure");
      fig.className = "ind-help-figure";
      fig.innerHTML =
        typeof factory === "function"
          ? factory()
          : `<div class="ind-help-diagram-fallback">Схема «${type}» недоступна</div>`;
      if (caption) {
        const cap = document.createElement("figcaption");
        cap.textContent = caption;
        fig.appendChild(cap);
      }
      box.appendChild(fig);
    });
  }

  async function loadCatalog() {
    if (catalog) return catalog;
    if (loading) return loading;
    loading = fetch("/static/indicator-help-catalog.json?v=" + CATALOG_VER)
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      })
      .then((data) => {
        catalog = data || {};
        return catalog;
      })
      .catch((e) => {
        catalog = {};
        console.warn("[ind-help] catalog", e);
        return catalog;
      })
      .finally(() => {
        loading = null;
      });
    return loading;
  }

  function fallbackEntry(id, title) {
    const name = title || id;
    return {
      title: name,
      group: "Индикатор",
      short: `«${name}» — слой технического анализа на графике Impulse.`,
      examples: [
        "Цена подошла к уровню, индикатор дал согласованный намёк — реакция совпала.",
        "Сигнал без реакции цены — идея пропущена, риск сохранён.",
      ],
      diagrams: [
        { type: "ma_trend", caption: "Общая идея: слой относительно цены." },
        { type: "levels", caption: "Сверяйте с уровнями поддержки и сопротивления." },
      ],
      sections: {
        what: `«${name}» — слой технического анализа. Он переводит историю баров в линии, зоны или маркеры на графике.`,
        why: "Новичку он помогает не смотреть только на «красивую» свечу, а видеть фон: импульс, тренд, канал или объём. Индикатор — помощник, не приказ купить или продать.",
        steps: [
          "Индикатор считается по истории цены (и объёма, если нужно).",
          "Результат рисуется на свечах или на отдельной шкале.",
          "Параметры (период и др.) задаются в настройках после Accept.",
          "Перед сделкой сверьте слой с уровнями и структурой свечей.",
        ],
        read: [
          "Сначала определите: тренд или коридор.",
          "Потом посмотрите, что показывает слой относительно цены / нуля / границ.",
          "Один индикатор без контекста — слабая идея.",
          "На малом таймфрейме шума больше — нужно подтверждение.",
        ],
        signals: [
          "Совпадение намёка индикатора с уровнем поддержки/сопротивления.",
          "Дивергенция: цена обновила экстремум, индикатор — нет.",
          "Смена режима после сжатия или долгого одностороннего хода.",
        ],
        tips: [
          "Сначала наблюдайте на истории, затем демо.",
          "Не включайте сразу десятки слоёв.",
        ],
      },
    };
  }

  /** Собирает секции из item.sections или из старых полей shows/how. */
  function resolveSections(item) {
    const s = item.sections || {};
    return {
      what: s.what || item.shows || "",
      why: s.why || "",
      steps: s.steps || [],
      read: s.read || [],
      signals: s.signals || [],
      tips: s.tips || [],
    };
  }

  async function openHelp(indicatorId, titleHint) {
    ensureHelpModal();
    const cat = await loadCatalog();
    const item = cat[indicatorId] || fallbackEntry(indicatorId, titleHint);
    const sec = resolveSections(item);

    setText("#ind-help-group", item.group || "");
    setText("#ind-help-title", item.title || titleHint || indicatorId);
    setText("#ind-help-lead", item.short || sec.what || "");
    setText("#ind-help-what", sec.what);
    setText("#ind-help-why", sec.why || "Помогает новичку читать рынок спокойнее и не торговать только «на глаз».");

    fillList(helpEl.querySelector("#ind-help-steps"), sec.steps);
    fillList(helpEl.querySelector("#ind-help-read"), sec.read);
    fillList(helpEl.querySelector("#ind-help-signals"), sec.signals);
    fillList(helpEl.querySelector("#ind-help-examples"), item.examples || []);
    fillList(helpEl.querySelector("#ind-help-tips"), sec.tips);

    setSectionVisible("#ind-help-sec-tips", !!(sec.tips && sec.tips.length));
    setSectionVisible("#ind-help-sec-examples", !!(item.examples && item.examples.length));
    setSectionVisible("#ind-help-sec-steps", !!(sec.steps && sec.steps.length));
    setSectionVisible("#ind-help-sec-read", !!(sec.read && sec.read.length));
    setSectionVisible("#ind-help-sec-signals", !!(sec.signals && sec.signals.length));

    renderDiagrams(item.diagrams || []);

    const body = helpEl.querySelector(".ind-help-body");
    if (body) body.scrollTop = 0;

    helpEl.hidden = false;
    document.body.classList.add("ind-help-open");
  }

  function closeHelp() {
    if (!helpEl) return;
    helpEl.hidden = true;
    document.body.classList.remove("ind-help-open");
  }

  global.ImpulseIndicatorHelp = {
    open: openHelp,
    close: closeHelp,
    loadCatalog,
  };
})(window);
