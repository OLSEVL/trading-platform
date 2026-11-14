"""Фоновый continuous-scan ботов + кольцевой лог для UI.

Start раньше только ставил status=running — реального обхода пар не было.
Этот модуль крутит цикл по universe, пишет шаги в log ring, отдаёт хвост в API.

Свечи (быстрый путь):
  RAM CandleStore → feather-архив → REST (полный / инкремент).
  Параллельно Bybit public WS держит store тёплым → круг 2+ почти без REST.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from impulse_platform.domain import ImpulseSignal, TradingMode
from impulse_platform.execution.bybit import BybitExecutor
from impulse_platform.execution.dry_run import DryRunExecutor
from impulse_platform.impulse import config as cfg
from impulse_platform.impulse.config import merge_impulse_config
from impulse_platform.impulse.strategy import analyze_symbol
from impulse_platform.marketdata.archive import FeatherCandleArchive, merge_candles
from impulse_platform.settings import get_settings
from impulse_platform.trading.paper import PaperEngine
from impulse_platform.events import EventBus

# Макс. параллельных REST/анализ воркеров (UI max=16; httpx pool=64)
_MAX_SCAN_WORKERS = 16
# Если в store есть ≥ need баров и последний бар не старше порога — REST не трогаем
_CACHE_FRESH_FACTOR = 2.5  # × timeframe_sec
# Инкрементальный REST: сколько последних баров догонять
_INCREMENTAL_LIMIT = 30


def _timeframe_seconds(tf: str) -> int:
    """Bybit interval → секунды бара (1,3,5,15,60,D…)."""
    t = str(tf).strip().upper()
    if t.isdigit():
        return max(60, int(t) * 60)
    mapping = {"D": 86400, "W": 604800, "M": 2592000}
    return mapping.get(t, 60)


@dataclass
class LogLine:
    """Одна строка активности бота для UI."""

    seq: int
    ts: float
    level: str  # info | hit | warn | error
    msg: str

    def to_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "ts": self.ts, "level": self.level, "msg": self.msg}


@dataclass
class BotScanState:
    """Состояние сканера одного бота в памяти процесса."""

    stop_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    seq: int = 0
    lines: deque[LogLine] = field(default_factory=lambda: deque(maxlen=800))
    lock: threading.Lock = field(default_factory=threading.Lock)
    round_no: int = 0
    current_symbol: str | None = None
    # Метрики последнего полного круга (для UI рядом с логом)
    last_round_sec: float | None = None
    last_round_pairs: int = 0  # размер universe в скане
    last_round_done: int = 0  # сколько реально обработали
    last_round_pps: float | None = None  # пар в секунду
    bybit_linear_total: int = 0  # сколько *USDT linear на Bybit при последнем refresh
    # Прогресс текущего круга (чтобы карточка не была пустой 1–2 минуты на all_linear)
    round_t0: float | None = None
    progress_done: int = 0
    progress_total: int = 0
    # Источники свечей за последний круг (cache / archive / rest_full / rest_inc)
    last_src_counts: dict[str, int] = field(default_factory=dict)


class BotScannerManager:
    """
    Менеджер фоновых потоков скана.
    deps: repo, bybit, candles, archive, ws — те же объекты, что в app.state.
    """

    def __init__(
        self,
        repo,
        bybit,
        candles,
        archive: FeatherCandleArchive | None = None,
        ws=None,
        events: EventBus | None = None,
    ) -> None:
        self.repo = repo
        self.bybit = bybit
        self.candles = candles
        self.archive = archive
        self.ws = ws
        self.events = events or EventBus()
        self._bots: dict[str, BotScanState] = {}
        self._lock = threading.Lock()
        # dry_run executor на весь процесс; demo/live — per-bot по ключам
        self._dry = DryRunExecutor()
        self._paper = PaperEngine(repo, self._dry)
        # Персист метрик круга: после рестарта uvicorn карточка сразу показывает last sec/pps
        # (data_dir — дисковый каталог; сама БД ботов теперь в MySQL)
        self._metrics_dir = Path(get_settings().data_dir).resolve() / "scan_metrics"
        self._metrics_dir.mkdir(parents=True, exist_ok=True)

    def _executor_for(self, bot) -> Any:
        mode = bot.settings.trading_mode
        if mode == TradingMode.DRY_RUN:
            return self._dry
        creds = bot.settings.credentials
        return BybitExecutor(
            creds.api_key,
            creds.api_secret,
            mode=mode,
        )

    def _metrics_path(self, bot_id: str) -> Path:
        return self._metrics_dir / f"{bot_id}.json"

    def _load_metrics(self, bot_id: str, st: BotScanState) -> None:
        path = self._metrics_path(bot_id)
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        st.last_round_sec = data.get("sec")
        st.last_round_pairs = int(data.get("pairs") or 0)
        st.last_round_done = int(data.get("done") or 0)
        st.last_round_pps = data.get("pps")
        st.bybit_linear_total = int(data.get("bybit_linear_total") or 0)
        st.round_no = int(data.get("round") or 0)
        src = data.get("src")
        if isinstance(src, dict):
            st.last_src_counts = {str(k): int(v) for k, v in src.items()}

    def _save_metrics(self, bot_id: str, st: BotScanState) -> None:
        payload = {
            "round": st.round_no,
            "sec": st.last_round_sec,
            "pairs": st.last_round_pairs,
            "done": st.last_round_done,
            "pps": st.last_round_pps,
            "bybit_linear_total": st.bybit_linear_total,
            "src": st.last_src_counts,
            "saved_at": time.time(),
        }
        try:
            self._metrics_path(bot_id).write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass

    def _state(self, bot_id: str) -> BotScanState:
        with self._lock:
            if bot_id not in self._bots:
                st = BotScanState()
                self._load_metrics(bot_id, st)
                self._bots[bot_id] = st
            return self._bots[bot_id]

    def log(self, bot_id: str, msg: str, level: str = "info") -> None:
        """Добавить строку в кольцевой буфер лога бота."""
        st = self._state(bot_id)
        with st.lock:
            st.seq += 1
            st.lines.append(LogLine(seq=st.seq, ts=time.time(), level=level, msg=msg))

    def get_log(self, bot_id: str, after: int = 0, limit: int = 200) -> dict[str, Any]:
        """Хвост лога после seq=after — для polling UI."""
        st = self._state(bot_id)
        bot = self.repo.get(bot_id)
        with st.lock:
            items = [ln.to_dict() for ln in st.lines if ln.seq > after][-limit:]
            next_seq = st.seq
            round_no = st.round_no
            current = st.current_symbol
            alive = st.thread is not None and st.thread.is_alive()
            universe_now = len(bot.scanned_symbols) if bot else st.last_round_pairs
            pairs = universe_now if universe_now else st.last_round_pairs
            src_counts = dict(st.last_src_counts)

            # Завершённый круг (из памяти или с диска после рестарта)
            sec = st.last_round_sec
            pps = st.last_round_pps
            done = st.last_round_done
            live = False
            # Пока круг идёт и финальных метрик ещё нет (или хотим live-прогресс) —
            # отдаём текущие sec/pps/done, чтобы карточка не была «—» ~90с на all_linear.
            if st.round_t0 is not None and st.progress_total > 0:
                live_sec = max(0.001, time.perf_counter() - st.round_t0)
                live_done = st.progress_done
                live_pps = live_done / live_sec if live_sec > 0 else 0.0
                # Если последнего завершённого ещё нет — показываем live как основные цифры
                if sec is None:
                    sec = live_sec
                    pps = live_pps
                    done = live_done
                    live = True
                round_stats = {
                    "round": round_no,
                    "sec": sec,
                    "pairs": pairs,
                    "done": done,
                    "pps": pps,
                    "bybit_linear_total": st.bybit_linear_total,
                    "live": live,
                    "live_sec": live_sec,
                    "live_done": live_done,
                    "live_pps": live_pps,
                    "live_total": st.progress_total,
                    "src": src_counts,
                    "ws": self.ws.stats() if self.ws is not None else None,
                }
            else:
                round_stats = {
                    "round": round_no,
                    "sec": sec,
                    "pairs": pairs,
                    "done": done,
                    "pps": pps,
                    "bybit_linear_total": st.bybit_linear_total,
                    "live": False,
                    "src": src_counts,
                    "ws": self.ws.stats() if self.ws is not None else None,
                }
        return {
            "items": items,
            "next": next_seq,
            "round": round_no,
            "current_symbol": current,
            "scanner_alive": alive,
            "status": bot.status if bot else "stopped",
            "round_stats": round_stats,
        }

    def is_alive(self, bot_id: str) -> bool:
        st = self._state(bot_id)
        return st.thread is not None and st.thread.is_alive()

    def start(self, bot_id: str) -> None:
        """Запуск (или перезапуск) фонового круга скана."""
        st = self._state(bot_id)
        # Если уже крутится — останавливаем и поднимаем заново (явный Start).
        if st.thread is not None and st.thread.is_alive():
            st.stop_event.set()
            st.thread.join(timeout=8)
        st.stop_event = threading.Event()
        # Не сбрасываем last_round_* — карточка показывает прошлый круг до конца нового
        st.current_symbol = None
        st.round_t0 = None
        st.progress_done = 0
        st.progress_total = 0
        # Bybit linear total для карточки (не блокируем старт надолго)
        try:
            total = len(self.bybit.fetch_linear_tickers())
            with st.lock:
                st.bybit_linear_total = total
            self._save_metrics(bot_id, st)
        except Exception:  # noqa: BLE001
            pass
        # WS: заранее подпишемся на текущий universe (если уже есть в БД)
        bot = self.repo.get(bot_id)
        if bot and self.ws is not None and bot.scanned_symbols:
            try:
                self.ws.set_watchlist(bot.scanned_symbols, bot.settings.timeframe)
            except Exception:  # noqa: BLE001
                pass
        t = threading.Thread(
            target=self._run_loop,
            args=(bot_id,),
            name=f"bot-scan-{bot_id}",
            daemon=True,
        )
        st.thread = t
        t.start()

    def stop(self, bot_id: str) -> None:
        """Сигнал остановки; поток сам выйдет из цикла."""
        st = self._state(bot_id)
        st.stop_event.set()
        self.log(bot_id, "Stop: запрошена остановка сканера", "warn")

    def stop_all(self) -> None:
        with self._lock:
            ids = list(self._bots.keys())
        for bot_id in ids:
            self.stop(bot_id)

    def _run_loop(self, bot_id: str) -> None:
        """Главный цикл: круг по всем парам universe → пауза → снова, пока running."""
        st = self._state(bot_id)
        self.log(bot_id, "Scanner: поток запущен (pool+archive+WS)", "info")
        try:
            while not st.stop_event.is_set():
                bot = self.repo.get(bot_id)
                if bot is None:
                    self.log(bot_id, "Бот удалён — выход", "error")
                    break
                if bot.status != "running":
                    self.log(bot_id, f"Статус={bot.status} — выход из цикла", "warn")
                    break

                symbols = list(bot.scanned_symbols or [])
                if not symbols:
                    self.log(bot_id, "Universe пуст — обновляю список пар…", "warn")
                    try:
                        symbols = self._refresh_universe(bot_id)
                    except Exception as exc:  # noqa: BLE001
                        self.log(bot_id, f"Universe fail: {exc}", "error")
                        bot = self.repo.get(bot_id)
                        if bot:
                            bot.status = "error"
                            bot.last_error = str(exc)
                            self.repo.save(bot)
                        break

                # Держим WS в синхроне с universe (после первого refresh / resume)
                if self.ws is not None:
                    try:
                        self.ws.set_watchlist(symbols, bot.settings.timeframe)
                    except Exception as exc:  # noqa: BLE001
                        self.log(bot_id, f"WS watchlist: {exc}", "warn")

                st.round_no += 1
                s = bot.settings
                workers = max(1, min(int(s.scan_workers or 1), _MAX_SCAN_WORKERS))
                self.log(
                    bot_id,
                    (
                        f"Круг #{st.round_no}: {len(symbols)} пар · TF={s.timeframe}m · "
                        f"workers={workers} · mode={s.trading_mode.value} · "
                        f"entry={s.entry_side_mode.value} · LVL={'on' if s.lvl_filter else 'off'} · "
                        f"MAX={'on' if s.max_enabled else 'off'}"
                    ),
                    "info",
                )

                # Параллельный обход с ограничением workers (как scan_workers в platform).
                hits_total = 0
                errors = 0
                done = 0
                src_counts: dict[str, int] = {}
                t_round = time.perf_counter()
                with st.lock:
                    st.round_t0 = t_round
                    st.progress_done = 0
                    st.progress_total = len(symbols)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futs = {
                        pool.submit(self._scan_symbol, bot_id, sym): sym for sym in symbols
                    }
                    for fut in as_completed(futs):
                        if st.stop_event.is_set():
                            break
                        sym = futs[fut]
                        try:
                            n, src = fut.result()
                            hits_total += n
                            done += 1
                            src_counts[src] = src_counts.get(src, 0) + 1
                        except Exception as exc:  # noqa: BLE001
                            errors += 1
                            done += 1
                            src_counts["error"] = src_counts.get("error", 0) + 1
                            self.log(bot_id, f"{sym}: ошибка — {exc}", "error")
                        with st.lock:
                            st.progress_done = done

                # Сброс dirty feather в фоне круга (не блокируем следующий цикл надолго)
                archived = 0
                if self.archive is not None:
                    try:
                        archived = self.archive.flush_from_store(self.candles)
                    except Exception as exc:  # noqa: BLE001
                        self.log(bot_id, f"Archive flush: {exc}", "warn")

                # Только метрики/лог — алгоритм хитов не меняем
                elapsed = time.perf_counter() - t_round
                pps = (done / elapsed) if elapsed > 0 else 0.0
                with st.lock:
                    st.last_round_sec = elapsed
                    st.last_round_pairs = len(symbols)
                    st.last_round_done = done
                    st.last_round_pps = pps
                    st.last_src_counts = dict(src_counts)
                    st.round_t0 = None
                    st.progress_done = 0
                    st.progress_total = 0
                self._save_metrics(bot_id, st)

                src_txt = " ".join(f"{k}={v}" for k, v in sorted(src_counts.items()))
                ws_txt = ""
                if self.ws is not None:
                    ws = self.ws.stats()
                    ws_txt = f" · ws_shards={ws.get('alive_shards')}/{ws.get('shards')} upserts={ws.get('upserts')}"
                self.log(
                    bot_id,
                    (
                        f"Круг #{st.round_no} готов за {elapsed:.1f}s: "
                        f"обработано {done}/{len(symbols)} · "
                        f"{pps:.1f} пар/с · сигналов={hits_total}, ошибок={errors} · "
                        f"src[{src_txt}] · feather={archived}{ws_txt}"
                    ),
                    "hit" if hits_total else "info",
                )

                # Пауза между кругами: scan_interval_sec из impulse-конфига (1–60).
                bot = self.repo.get(bot_id)
                pause = cfg.scan_interval_sec((bot.settings.impulse if bot else None) or {})
                steps = max(1, int(pause / 0.1))
                for _ in range(steps):
                    if st.stop_event.is_set():
                        break
                    time.sleep(0.1)
        finally:
            st.current_symbol = None
            self.log(bot_id, "Scanner: поток остановлен", "warn")

    def _refresh_universe(self, bot_id: str) -> list[str]:
        bot = self.repo.get(bot_id)
        if bot is None:
            return []
        u = bot.settings.universe
        # Сколько всего linear USDT на Bybit (до фильтров бота) — для карточки «Круг скана»
        try:
            linear_total = len(self.bybit.fetch_linear_tickers())
        except Exception:  # noqa: BLE001
            linear_total = 0
        symbols = self.bybit.build_universe(
            top_n=u.top_n,
            min_turnover24h=u.min_turnover24h,
            whitelist=u.whitelist,
            blacklist=u.blacklist,
            mode=u.mode.value,
        )
        bot.scanned_symbols = symbols
        if not bot.selected_symbol and symbols:
            bot.selected_symbol = symbols[0]
        bot.last_error = None
        self.repo.save(bot)
        st = self._state(bot_id)
        with st.lock:
            st.bybit_linear_total = linear_total
        self.log(
            bot_id,
            (
                f"Universe: в скане {len(symbols)} пар · на Bybit linear USDT={linear_total} · "
                f"mode={u.mode.value} · top_n={u.top_n} · min_turn={u.min_turnover24h}"
            ),
            "info",
        )
        if self.ws is not None:
            try:
                self.ws.set_watchlist(symbols, bot.settings.timeframe)
            except Exception:  # noqa: BLE001
                pass
        return symbols

    def _is_fresh(self, series: list, timeframe: str, need: int) -> bool:
        """Свежесть по времени ПОСЛЕДНЕГО бара (не по touch RAM — иначе feather казался бы always-fresh)."""
        if len(series) < need:
            return False
        last_t = int(series[-1].time)
        fresh_sec = _timeframe_seconds(timeframe) * _CACHE_FRESH_FACTOR
        return (time.time() - last_t) <= fresh_sec

    def _ensure_series(self, symbol: str, timeframe: str, need: int) -> tuple[list, str]:
        """
        Достаёт ≥need баров: RAM → feather → REST full/incremental.
        Возвращает (candles, source_tag).
        """
        need = max(50, int(need))
        tf_sec = _timeframe_seconds(timeframe)
        fresh_sec = tf_sec * _CACHE_FRESH_FACTOR

        # 1) RAM (в т.ч. прогретая WS)
        series = self.candles.get_series(symbol, timeframe)
        if self._is_fresh(series, timeframe, need):
            return series[-need:], "cache"

        # 2) Feather → RAM (история между рестартами; хвост всё равно догоним REST/WS)
        if self.archive is not None:
            disk = self.archive.load(symbol, timeframe, limit=max(need, self.archive.maxlen))
            if disk:
                series = merge_candles(series, disk, self.candles.maxlen)
                self.candles.set_series(symbol, timeframe, series)
                # После рестарта feather почти всегда «устарел» на минуты — ниже rest_inc.
                if self._is_fresh(series, timeframe, need):
                    return series[-need:], "archive"

        # 3) REST: полный bootstrap или инкремент хвоста
        last_t = series[-1].time if series else None
        now = int(time.time())
        if last_t is not None and len(series) >= max(50, need // 2):
            # Догоняем с последнего бара (небольшой limit — дёшево)
            start_ms = max(0, (last_t - tf_sec) * 1000)
            incoming = self.bybit.fetch_klines(
                symbol,
                interval=timeframe,
                limit=_INCREMENTAL_LIMIT,
                start_ms=start_ms,
            )
            series = self.candles.merge_series(symbol, timeframe, incoming)
            src = "rest_inc"
        else:
            incoming = self.bybit.fetch_klines(symbol, interval=timeframe, limit=need)
            series = self.candles.merge_series(symbol, timeframe, incoming)
            src = "rest_full"

        # Если после REST всё ещё дыряво по свежести — ещё один короткий хвост
        last_t2 = series[-1].time if series else None
        if last_t2 is not None and (now - last_t2) > fresh_sec:
            tail = self.bybit.fetch_klines(symbol, interval=timeframe, limit=5)
            series = self.candles.merge_series(symbol, timeframe, tail)

        if self.archive is not None:
            self.archive.mark_dirty(symbol, timeframe)
        return series[-need:] if series else series, src

    def _maybe_telegram(self, bot, hit: ImpulseSignal, series: list) -> None:
        imp = bot.settings.impulse or {}
        if not imp.get("telegram_enabled"):
            return
        from impulse_platform.notify.telegram import TelegramNotifier

        tg = TelegramNotifier(
            str(imp.get("telegram_bot_token") or ""),
            str(imp.get("telegram_chat_id") or ""),
        )
        if not tg.enabled:
            return
        candles = [c.model_dump() if hasattr(c, "model_dump") else c for c in series[-60:]]
        tg.send_signal(
            hit,
            candles=candles,
            send_chart=bool(imp.get("telegram_send_chart", True)),
            chart_candles=int(imp.get("telegram_chart_candles") or 50),
        )

    def _load_mtf(self, symbol: str, impulse_cfg: dict) -> dict[str, list[dict]]:
        """Реальные M5/M15/M30 серии для LVL (не пустой mtf={})."""
        mtf: dict[str, list[dict]] = {}
        takes = cfg.mtf_take_map(impulse_cfg)
        # Bybit interval ключ = минуты строкой
        for dash_tf, take in takes.items():
            interval = str(dash_tf)
            try:
                series, _src = self._ensure_series(symbol, interval, int(take))
                mtf[interval] = [c.model_dump() for c in series]
            except Exception:  # noqa: BLE001
                mtf[interval] = []
        return mtf

    def _scan_symbol(self, bot_id: str, symbol: str) -> tuple[int, str]:
        """Один символ: MTF + analyze_symbol + alerts/paper + settlement."""
        st = self._state(bot_id)
        if st.stop_event.is_set():
            return 0, "skip"
        st.current_symbol = symbol
        bot = self.repo.get(bot_id)
        if bot is None or bot.status != "running":
            return 0, "skip"

        t0 = time.perf_counter()
        limit = int(bot.settings.impulse.get("count") or 400)
        series, src = self._ensure_series(symbol, bot.settings.timeframe, limit)
        if len(series) < 50:
            self.log(bot_id, f"{symbol}: мало свечей ({len(series)}) · {src}", "warn")
            return 0, src

        closed = [c.model_dump() for c in series[:-1]]
        partial = series[-1].model_dump()
        impulse_cfg = merge_impulse_config(
            {
                **bot.settings.impulse,
                "entry_side_mode": bot.settings.entry_side_mode.value,
                "lvl_filter": bot.settings.lvl_filter,
                "max_enabled": bot.settings.max_enabled,
            }
        )
        # HTF для LVL — отдельные серии, не пустой overlay из 2 бакетов
        mtf = self._load_mtf(symbol, impulse_cfg)
        result = analyze_symbol(
            symbol,
            closed,
            partial,
            impulse_cfg,
            mtf=mtf,
            bot_id=bot_id,
        )
        ms = int((time.perf_counter() - t0) * 1000)
        bar_sec = _timeframe_seconds(bot.settings.timeframe)
        risk = bot.settings.risk
        last_price = float(partial.get("close") or 0)
        last_bar = int(partial.get("time") or 0)

        # Settlement открытых позиций по символу (SL/TP/max_hold)
        paper = PaperEngine(self.repo, self._executor_for(bot))
        for closed_t in paper.settle_open(
            bot_id, symbol, last_price, last_bar, risk=risk, bar_seconds=bar_sec
        ):
            self.log(
                bot_id,
                (
                    f"CLOSE {closed_t.symbol} {closed_t.side.upper()} · {closed_t.exit_reason} · "
                    f"pnl={closed_t.pnl_usdt}"
                ),
                "hit" if (closed_t.pnl_usdt or 0) >= 0 else "warn",
            )
            self.events.publish(bot_id, "trade_close", closed_t.model_dump())

        alerts: list[ImpulseSignal] = list(result.get("alerts") or [])
        paper_sig: ImpulseSignal | None = result.get("paper")
        new_hits = 0

        for hit in alerts:
            if not paper.can_alert(bot_id, symbol, impulse_cfg):
                self.log(bot_id, f"{symbol}: alert blocked by occupancy", "info")
                break
            if not self.repo.append_signal(bot_id, hit):
                continue
            new_hits += 1
            prev_tag = " prev" if hit.is_prev else ""
            self.log(
                bot_id,
                (
                    f"HIT {symbol} {hit.side.upper()} · {hit.label or hit.strategy_id}{prev_tag} · "
                    f"{hit.color} · conf={hit.confidence:.2f} · bar={hit.signal_timestamp} · "
                    f"close={hit.close} · {ms}ms · {src}"
                ),
                "hit",
            )
            self.events.publish(bot_id, "signal", hit.model_dump())
            # Telegram (если включён в impulse-конфиге)
            try:
                self._maybe_telegram(bot, hit, series)
            except Exception:  # noqa: BLE001
                pass

        # Paper trade — один на paper-сигнал (если риск позволяет)
        if paper_sig is not None:
            ok, why = paper.can_open(bot_id, symbol, impulse_cfg, risk)
            if ok:
                trade = paper.open_from_signal(
                    bot_id,
                    paper_sig,
                    mode=bot.settings.trading_mode,
                    risk=risk,
                    bar_seconds=bar_sec,
                )
                if trade is not None:
                    self.log(
                        bot_id,
                        (
                            f"OPEN {trade.symbol} {trade.side.upper()} · qty={trade.qty} · "
                            f"entry={trade.entry_price} · sl={trade.sl} · tp={trade.tp} · "
                            f"{trade.mode}"
                        ),
                        "hit",
                    )
                    self.events.publish(bot_id, "trade_open", trade.model_dump())
            elif why:
                self.log(bot_id, f"{symbol}: paper skip · {why}", "info")

        if new_hits == 0 and not alerts:
            self.log(
                bot_id,
                f"{symbol}: пусто · bars={len(series)} · {ms}ms · {src}",
                "info",
            )
        return new_hits, src
