/**
 * Контроллер пошаговых анимаций (.entry-anim) для пособия RdnScalp.
 * Тот же паттерн, что sweep_raid_strategy_anim.js в старом platform:
 * JS переключает класс is-step-N, SVG-группы data-anim-step подсвечиваются CSS.
 * Вынесен в отдельный файл с ?v=… чтобы удалённые браузеры не брали
 * закэшированную HTML-страницу без скрипта.
 */
(function () {
    'use strict';

    var DEFAULT_STEP_MS = 2400;
    /* Словарь/теория: чуть медленнее — новичок читает подпись к шагу */
    var TERM_STEP_MS = 2800;
    var AUTO_PLAY_HASHES = {
        '#entry-animations': true,
        '#animations': true
    };

    function prefersReducedMotion() {
        return window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    }

    function parseSteps(root) {
        var raw = root.getAttribute('data-anim-steps');
        if (!raw) {
            return [];
        }
        try {
            return JSON.parse(raw);
        } catch (err) {
            try {
                return JSON.parse(raw.replace(/\u2014/g, '-').replace(/[\u2190-\u21FF]/g, ''));
            } catch (err2) {
                console.warn('entry-anim: не удалось прочитать data-anim-steps', root, err2);
                return [];
            }
        }
    }

    /* data-anim-ms на карточке переопределяет паузу между шагами (мс). */
    function resolveStepMs(root) {
        var attr = root.getAttribute('data-anim-ms');
        var parsed = attr ? parseInt(attr, 10) : NaN;
        if (!isNaN(parsed) && parsed >= 800 && parsed <= 8000) {
            return prefersReducedMotion() ? Math.max(parsed, 3600) : parsed;
        }
        var isTerm = !!(root.closest && root.closest('#term-animations'));
        var base = isTerm ? TERM_STEP_MS : DEFAULT_STEP_MS;
        return prefersReducedMotion() ? Math.max(base, 3600) : base;
    }

    function initEntryAnim(root) {
        var steps = parseSteps(root);
        var maxStep = steps.length > 0 ? steps.length : 4;
        var captionEl = root.querySelector('.anim-caption');
        var indicatorEl = root.querySelector('.anim-step-indicator');
        var playBtn = root.querySelector('.anim-play');
        var replayBtn = root.querySelector('.anim-replay');
        var current = 0;
        var timer = null;
        var playing = false;
        var stepMs = resolveStepMs(root);

        function clearStepClasses() {
            var i;
            for (i = 1; i <= Math.max(maxStep, 5); i += 1) {
                root.classList.remove('is-step-' + i);
            }
            root.classList.remove('is-static');
        }

        function renderStep(n) {
            clearStepClasses();
            if (n <= 0) {
                root.classList.add('is-idle');
                if (captionEl) {
                    captionEl.textContent = 'Нажмите ▶ Показать';
                }
                if (indicatorEl) {
                    indicatorEl.textContent = '— / ' + maxStep;
                }
                return;
            }
            root.classList.remove('is-idle');
            root.classList.add('is-step-' + n);
            if (captionEl && steps[n - 1]) {
                captionEl.textContent = steps[n - 1];
            }
            if (indicatorEl) {
                indicatorEl.textContent = String(n) + ' / ' + String(maxStep);
            }
        }

        function stop() {
            playing = false;
            if (timer) {
                clearInterval(timer);
                timer = null;
            }
            if (playBtn) {
                playBtn.textContent = '▶ Показать';
            }
        }

        function tick() {
            if (current >= maxStep) {
                stop();
                return;
            }
            current += 1;
            renderStep(current);
        }

        function play() {
            if (playing) {
                stop();
                return;
            }
            if (current >= maxStep) {
                current = 0;
            }
            playing = true;
            if (playBtn) {
                playBtn.textContent = '⏸ Пауза';
            }
            tick();
            timer = setInterval(tick, stepMs);
        }

        function replay() {
            stop();
            current = 0;
            renderStep(0);
            play();
        }

        if (playBtn) {
            playBtn.addEventListener('click', play);
        }
        if (replayBtn) {
            replayBtn.addEventListener('click', replay);
        }

        root.setAttribute('data-anim-ready', '1');
        renderStep(0);
    }

    function boot() {
        var nodes = document.querySelectorAll('.entry-anim');
        var i;

        if (!nodes.length) {
            return;
        }

        document.body.setAttribute('data-entry-anim-js', '1');

        for (i = 0; i < nodes.length; i += 1) {
            initEntryAnim(nodes[i]);
        }

        /* При переходе по якорю анимаций — автозапуск первой карточки блока */
        var hash = window.location.hash;
        if (AUTO_PLAY_HASHES[hash]) {
            var scope = document.querySelector(hash);
            var first = scope
                ? scope.querySelector('.entry-anim .anim-play')
                : (nodes[0] && nodes[0].querySelector('.anim-play'));
            if (first) {
                window.setTimeout(function () {
                    first.click();
                }, 600);
            }
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
