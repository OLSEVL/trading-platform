"""Фоновый continuous-scan ботов + кольцевой лог для UI.

Start раньше только ставил status=running — реального обхода пар не было.
Этот модуль крутит цикл по universe, пишет шаги в log ring, отдаёт хвост в API.

Свечи (как live-скан старой platform):
  Горячий круг читает только RAM (её греет Bybit WS).
  Feather/REST — фоновый warm, не внутри круга.
  M5/M15/H1 собираются из M1 в памяти (аналог seriesBundle).
  Тяжёлый analyze (Strong Level / Impulse) — отдельные процессы, не GIL.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from impulse_platform.domain import BotSignal, ImpulseSignal, TradingMode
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
# Круг all_linear ~5–7 мин: settle только в начале круга → SL→BE опаздывает.
# Повторяем settle открытых не реже этого интервала во время скана.
# Не чаще: mid-round settle ~2–4s; если интервал ≤ длительности — скан почти стоит.
_SETTLE_DURING_ROUND_SEC = 12.0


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
    # Символы с open-сделками в текущем круге — settle только по ним (не 830× MySQL).
    open_symbols: set[str] = field(default_factory=set)
    # Счётчик «пусто» в круге — не логируем каждую пару (lock + spam).
    empty_log_n: int = 0
    # Поколение круга: mid-settle loop выходит, если generation сменилось.
    settle_gen: int = 0
    _settle_bg_alive: bool = False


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
        # Фоновый догон свечей: горячий круг сюда не ждёт (как Redis warm на старой).
        self._warm_q: deque[tuple[str, str, int]] = deque(maxlen=8000)
        self._warm_seen: set[tuple[str, str, int]] = set()
        self._warm_lock = threading.Lock()
        self._proc_pool: ProcessPoolExecutor | None = None
        self._proc_n = 0
        threading.Thread(target=self._warm_loop, name="candle-warm", daemon=True).start()
        # Сторож: перезапускает мёртвый поток скана у running-бота (MySQL-блип и т.п.).
        threading.Thread(target=self._watchdog_loop, name="scan-watchdog", daemon=True).start()

    def _executor_for(self, bot) -> Any:
        """Кэш executor по bot+mode — иначе каждый settle/скан открывал новый httpx."""
        mode = bot.settings.trading_mode
        if mode == TradingMode.DRY_RUN:
            return self._dry
        key, secret = bot.settings.credentials.for_mode(mode)
        cache_key = (str(bot.id), str(mode.value if hasattr(mode, "value") else mode), key)
        cached = getattr(self, "_exec_cache", None)
        if cached is None:
            self._exec_cache = {}
            cached = self._exec_cache
        ex = cached.get(cache_key)
        if ex is None:
            ex = BybitExecutor(key, secret, mode=mode, timeout=8.0)
            cached[cache_key] = ex
        return ex

    def _sync_ws_hub(self, symbols: list[str] | None, timeframe: str) -> None:
        """Один общий WS watchlist на всех running-ботов.

        Раньше каждый бот на старте круга звал set_watchlist → при пустом
        scanned или смене generation шарды рвались (reconnects↑) и на графике
        появлялись дыры vs Bybit. Пустой список игнорируем; берём union.
        """
        if self.ws is None:
            return
        # ТФ бота на сокет не влияет: слушаем только M1, старшие бары складываются из неё.
        _ = timeframe
        merged: set[str] = {s.upper() for s in (symbols or []) if s}
        with self._lock:
            bot_ids = list(self._bots.keys())
        for oid in bot_ids:
            st = self._bots.get(oid)
            if st is None or st.thread is None or not st.thread.is_alive():
                continue
            other = self.repo.get(oid)
            if other is None:
                continue
            for s in other.scanned_symbols or []:
                if s:
                    merged.add(str(s).upper())
        if not merged:
            return
        # Сокет всегда слушает M1. Старший ТФ бота собирается из этих минут.
        # Иначе смена ТФ рвёт шарды и на графике остаются чужие пропуски.
        watch = sorted(merged)
        try:
            self.ws.set_watchlist(watch, "1")
        except Exception:  # noqa: BLE001
            return
        # Догон — только когда список пар реально сменился, не на каждом круге.
        if watch == getattr(self, "_m1_watch_sent", None):
            return
        self._m1_watch_sent = watch
        on_watch = getattr(self, "on_m1_watch", None)
        if on_watch is not None:
            try:
                on_watch(watch)
            except Exception:  # noqa: BLE001
                pass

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

    def _watchdog_loop(self) -> None:
        """Сторож: если у running-бота поток скана умер — поднять заново.

        Нужен как «последний рубеж»: любой неотловленный сбой (MySQL-блип,
        ошибка в круге, сломанный пул) не должен оставлять бота навсегда без скан.
        """
        while True:
            time.sleep(15)
            try:
                bots = self.repo.list_bots()
            except Exception:  # noqa: BLE001
                continue
            for bot in bots:
                if bot.status != "running":
                    continue
                st = self._state(bot.id)
                if st.stop_event.is_set():
                    continue
                if st.thread is not None and st.thread.is_alive():
                    continue
                self.log(bot.id, "Watchdog: поток скана мёртв — перезапуск", "warn")
                try:
                    self.start(bot.id)
                except Exception as exc:  # noqa: BLE001
                    self.log(bot.id, f"Watchdog: перезапуск не удался: {exc}", "error")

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
        # WS: общий hub по всем running-ботам (не рвать шарды пустым/частным списком)
        bot = self.repo.get(bot_id)
        if bot:
            self._sync_ws_hub(bot.scanned_symbols or [], bot.settings.timeframe)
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
        pool = getattr(self, "_proc_pool", None)
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
            self._proc_pool = None

    def _universe_mismatch(self, bot) -> bool:
        """top_n в настройках, а scanned_symbols — старый all_linear (830)."""
        u = bot.settings.universe
        mode = u.mode.value if hasattr(u.mode, "value") else str(u.mode)
        n = len(bot.scanned_symbols or [])
        if n == 0:
            return True
        if mode == "top_n":
            limit = int(u.top_n or 0)
            if limit > 0 and n != limit:
                return True
        return False

    def _warm_loop(self) -> None:
        """REST/feather вне круга скана. Несколько потоков, чтобы RAM прогрелась за секунды."""
        def _one(item: tuple[str, str, int]) -> None:
            sym, tf, need = item
            try:
                self._ensure_series(sym, tf, need)
            except Exception:  # noqa: BLE001
                pass
            finally:
                with self._warm_lock:
                    self._warm_seen.discard(item)

        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="warm") as pool:
            while True:
                batch: list[tuple[str, str, int]] = []
                with self._warm_lock:
                    while self._warm_q and len(batch) < 6:
                        batch.append(self._warm_q.popleft())
                if not batch:
                    time.sleep(0.05)
                    continue
                list(pool.map(_one, batch))

    def _queue_warm(self, symbol: str, timeframe: str, need: int) -> None:
        key = (str(symbol).upper(), str(timeframe), int(need))
        with self._warm_lock:
            if key in self._warm_seen:
                return
            self._warm_seen.add(key)
            self._warm_q.append(key)

    def _kick_warm(self, symbols: list[str], timeframe: str, need: int) -> None:
        for sym in symbols:
            self._queue_warm(sym, timeframe, need)

    def _reset_cpu_pool(self) -> None:
        """Сбросить (возможно сломанный) пул процессов, чтобы пересоздать его."""
        pool = self._proc_pool
        self._proc_pool = None
        if pool is None:
            return
        try:
            pool.shutdown(wait=False, cancel_futures=True)
        except Exception:  # noqa: BLE001
            pass

    def _cpu_pool(self) -> tuple[ProcessPoolExecutor, int]:
        """Постоянный пул процессов под DGT/Impulse (потоки упираются в GIL).

        Если пул сломан (BrokenProcessPool: убитый воркер, OOM, перегрузка) —
        пересоздаём его, а не роняем поток скана навсегда.
        """
        if self._proc_pool is not None and getattr(self._proc_pool, "_broken", False):
            self._reset_cpu_pool()
        if self._proc_pool is None:
            import multiprocessing as mp

            n = max(2, (os.cpu_count() or 4) - 1)
            ctx = mp.get_context("spawn")
            self._proc_pool = ProcessPoolExecutor(max_workers=n, mp_context=ctx)
            self._proc_n = n
        return self._proc_pool, self._proc_n

    @staticmethod
    def _bar_dict(c) -> dict:
        if isinstance(c, dict):
            return c
        return {
            "time": int(c.time),
            "open": float(c.open),
            "high": float(c.high),
            "low": float(c.low),
            "close": float(c.close),
            "volume": float(getattr(c, "volume", 0) or 0),
        }

    def _series_hot(self, symbol: str, timeframe: str, need: int) -> tuple[list, str]:
        """Только RAM. Промах → очередь warm, круг не ждёт feather/REST.

        Старший ТФ не лежит в очереди: берём M1 и складываем бакеты здесь.
        """
        if str(timeframe) != "1":
            tf_sec = _timeframe_seconds(timeframe)
            ratio = max(1, tf_sec // 60)
            m1_need = min(int(self.candles.maxlen), max(int(need) * ratio, 60))
            m1, src = self._series_hot(symbol, "1", m1_need)
            if not m1:
                return [], src
            from impulse_platform.marketdata.m1_book import aggregate_candles

            agg = aggregate_candles(m1, tf_sec)
            if not agg:
                return [], src
            return (agg[-need:] if len(agg) > need else agg), src
        series = self.candles.get_series(symbol, timeframe)
        if self._is_fresh(series, timeframe, max(20, min(need, 80))):
            # Для анализа хватает хвоста; полный need догонит warm, если короче.
            if len(series) >= need:
                return series[-need:], "cache"
            if len(series) >= max(30, need // 5):
                self._queue_warm(symbol, timeframe, need)
                return series, "cache"
        self._queue_warm(symbol, timeframe, need)
        if len(series) >= max(30, min(80, need // 5)):
            return series, "ram_stale"
        return [], "cold"

    def _mtf_from_m1(self, series: list, takes: dict[str, int]) -> dict[str, list]:
        """M5/M15/H1 из одного M1 — как seriesBundle на старой platform."""
        from impulse_platform.impulse.levels import aggregate_m1_to_tf

        rows = [self._bar_dict(c) for c in series]
        out: dict[str, list] = {}
        for tf, take in takes.items():
            minutes = int(tf)
            bars = aggregate_m1_to_tf(rows, max(60, minutes * 60))
            out[str(tf)] = bars[-int(take) :] if take else bars
        return out

    def _run_loop(self, bot_id: str) -> None:
        """Главный цикл: круг по всем парам universe → пауза → снова, пока running."""
        st = self._state(bot_id)
        self.log(bot_id, "Scanner: поток запущен (pool+archive+WS)", "info")
        round_fails = 0  # подряд идущих сбоев круга (сброс при успехе)
        try:
            while not st.stop_event.is_set():
                try:
                    bot = self.repo.get(bot_id)
                except Exception as exc:  # noqa: BLE001
                    # MySQL-блип на верхнем уровне цикла не должен убивать поток скана.
                    round_fails += 1
                    self.log(
                        bot_id,
                        f"repo.get сбой ({type(exc).__name__}): {exc} — повтор",
                        "error",
                    )
                    if round_fails >= 30:
                        self.log(bot_id, "БД недоступна слишком долго — выход", "error")
                        break
                    for _ in range(20):  # backoff ~2s, с реакцией на stop
                        if st.stop_event.is_set():
                            break
                        time.sleep(0.1)
                    continue
                if bot is None:
                    self.log(bot_id, "Бот удалён — выход", "error")
                    break
                if bot.status != "running":
                    self.log(bot_id, f"Статус={bot.status} — выход из цикла", "warn")
                    break

                symbols = list(bot.scanned_symbols or [])
                # top_n=200 не должен сканить старый all_linear на 830 пар.
                if self._universe_mismatch(bot):
                    self.log(bot_id, "Universe не совпадает с настройками — обновляю…", "warn")
                    try:
                        symbols = self._refresh_universe(bot_id)
                        bot = self.repo.get(bot_id) or bot
                    except Exception as exc:  # noqa: BLE001
                        self.log(bot_id, f"Universe fail: {exc}", "error")
                        bot = self.repo.get(bot_id)
                        if bot:
                            bot.status = "error"
                            bot.last_error = str(exc)
                            # Не save() целиком — иначе можно затереть свежий risk из UI
                            self.repo.save_runtime(bot)
                        break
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
                            self.repo.save_runtime(bot)
                        break

                # WS hub: union всех ботов, без reconnect на каждый круг если список тот же
                self._sync_ws_hub(symbols, bot.settings.timeframe)

                s = bot.settings
                strat = str(getattr(s, "strategy", None) or "impulse")
                # llm_analyst: не крутит universe — ждёт API / Telegram callback / гибрид HIT.
                if strat == "llm_analyst":
                    la = getattr(s, "llm_analyst", None)
                    hybrid_on = bool(getattr(la, "hybrid_enabled", False)) if la else False
                    src = str(getattr(la, "hybrid_source_bot_id", "") or "") if la else ""
                    self.log(
                        bot_id,
                        (
                            "LLM-аналитик online · скан пар выкл · "
                            f"hybrid={'on→'+src if hybrid_on and src else ('on (нет source id)' if hybrid_on else 'off')} · "
                            "Telegram-кнопки слушает poller"
                        ),
                        "info",
                    )
                    # Короткий sleep с возможностью stop; не жжём CPU.
                    for _ in range(30):
                        if st.stop_event.is_set():
                            break
                        st.stop_event.wait(1.0)
                    continue

                st.round_no += 1
                workers = max(1, min(int(s.scan_workers or 1), _MAX_SCAN_WORKERS))
                # Strong Trend / Strong Level не используют LVL/MAX/импульс-профили.
                if strat == "strong_trend_telegram":
                    round_flags = f"strategy=strong_trend_telegram · streak={int((s.strong_trend_telegram or {}).get('streak_len') or 6)}"
                elif strat == "strong_level":
                    slc = s.strong_level or {}
                    round_flags = (
                        f"strategy=strong_level · mode={slc.get('entry_mode') or 'bounce'} · "
                        f"sources≥{int(slc.get('min_sources') or 2)} · "
                        f"str≥{float(slc.get('min_level_strength') or 0):.0f}"
                    )
                elif str(strat).startswith("rdn_"):
                    round_flags = f"strategy={strat} · RdnScalp scenario"
                else:
                    round_flags = (
                        f"strategy={strat} · entry={s.entry_side_mode.value} · "
                        f"LVL={'on' if s.lvl_filter else 'off'} · "
                        f"MAX={'on' if s.max_enabled else 'off'}"
                    )
                self.log(
                    bot_id,
                    (
                        f"Круг #{st.round_no}: {len(symbols)} пар · TF={s.timeframe}m · "
                        f"workers={workers} · mode={s.trading_mode.value} · "
                        f"{round_flags}"
                    ),
                    "info",
                )

                # Open-символы первыми; settle — в фоне, не держит старт круга
                # (при 100+ open settle был 40–90с и «круг» казался 7 минут).
                # Тот же потолок, что cards/fast-settle — иначе «хвост» open не приоритезируется.
                open_syms = {
                    t.symbol.upper()
                    for t in self.repo.list_trades(bot_id, status="open", limit=2000)
                }
                with st.lock:
                    st.open_symbols = set(open_syms)
                    st.empty_log_n = 0
                if open_syms:
                    symbols = [s for s in symbols if s.upper() in open_syms] + [
                        s for s in symbols if s.upper() not in open_syms
                    ]

                # Стартовый settle + mid-round (раз в _SETTLE_DURING_ROUND_SEC),
                # иначе wick/BE ждут конца круга all_linear (минуты).
                st.settle_gen += 1
                settle_gen = st.settle_gen
                if not st._settle_bg_alive:
                    bot_live = bot

                    def _start_settle() -> None:
                        st._settle_bg_alive = True
                        try:
                            self._settle_open_positions_fast(bot_id, bot_live)
                        except Exception as exc:  # noqa: BLE001
                            self.log(bot_id, f"fast settle: {exc}", "warn")
                        finally:
                            st._settle_bg_alive = False

                    threading.Thread(
                        target=_start_settle,
                        name=f"settle0-{bot_id[:8]}",
                        daemon=True,
                    ).start()

                def _mid_settle_loop(oid: str = bot_id, gen: int = settle_gen) -> None:
                    """Пока тот же settle_gen — quiet wick/mark settle каждые N сек."""
                    while not st.stop_event.is_set() and st.settle_gen == gen:
                        time.sleep(_SETTLE_DURING_ROUND_SEC)
                        if st.stop_event.is_set() or st.settle_gen != gen:
                            break
                        if st._settle_bg_alive:
                            continue
                        st._settle_bg_alive = True
                        try:
                            live = self.repo.get(oid) or bot
                            self._settle_open_positions_fast(oid, live, quiet=True)
                        except Exception as exc:  # noqa: BLE001
                            self.log(oid, f"mid settle: {exc}", "warn")
                        finally:
                            st._settle_bg_alive = False

                threading.Thread(
                    target=_mid_settle_loop,
                    name=f"settle-mid-{bot_id[:8]}",
                    daemon=True,
                ).start()

                # Один снимок бота на круг: не SELECT * из MySQL на каждую пару.
                t_round = time.perf_counter()
                with st.lock:
                    st.round_t0 = t_round
                    st.progress_done = 0
                    st.progress_total = len(symbols)
                try:
                    hits_total, errors, done, src_counts = self._scan_round(
                        bot_id, bot, symbols, st, strat, workers
                    )
                except Exception as exc:  # noqa: BLE001
                    # Круг не должен убивать поток скана: сломанный ProcessPool
                    # (BrokenProcessPool) / разовый сбой → пересоздать пул и повторить.
                    round_fails += 1
                    self.log(
                        bot_id,
                        f"Круг упал ({type(exc).__name__}): {exc} — пересоздаю пул",
                        "error",
                    )
                    self._reset_cpu_pool()
                    with st.lock:
                        st.round_t0 = None
                        st.progress_done = 0
                        st.progress_total = 0
                    if round_fails >= 10:
                        self.log(bot_id, "Слишком много сбоев круга подряд — выход", "error")
                        break
                    for _ in range(20):  # backoff ~2s, с реакцией на stop
                        if st.stop_event.is_set():
                            break
                        time.sleep(0.1)
                    continue
                round_fails = 0

                # Метрики круга — ДО feather flush. Иначе WS dirty≈830 пар/мин
                # и load+merge+write каждого .feather раздувают «круг» до 5–7 мин.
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

                # Feather: порция dirty в фоне, не блокирует следующий круг.
                archived = 0
                if self.archive is not None:
                    try:
                        dirty = self.archive.dirty_keys()
                        # Лимит за круг — иначе I/O на 800×1MB файлов.
                        batch = dirty[:80]
                        archived = len(batch)

                        def _flush_bg(keys: list[tuple[str, str]] = batch) -> None:
                            try:
                                self.archive.flush_from_store(self.candles, keys=keys)
                            except Exception:  # noqa: BLE001
                                pass

                        if batch:
                            threading.Thread(
                                target=_flush_bg,
                                name=f"feather-flush-{bot_id[:8]}",
                                daemon=True,
                            ).start()
                    except Exception as exc:  # noqa: BLE001
                        self.log(bot_id, f"Archive flush: {exc}", "warn")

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

    def _settle_open_positions_fast(
        self, bot_id: str, bot, *, quiet: bool = False
    ) -> None:
        """Приоритетный settle открытых: ticker→BE, затем короткий wick из RAM.

        Раньше каждый символ ходил в `_ensure_series` (REST) + blocking Bybit
        amend/close → fast settle 300s+ на ~50 пар. Полный OHLC-replay на
        70–150 open давал +60–90с и раздувал круг — убрали.

        Сейчас:
          (1) все last из tickers;
          (2) settle по mark — мгновенный SL→BE / выход если last за уровнем;
          (3) wick-settle только по хвосту RAM (последние ~5 баров), без REST —
              закрывает «пробил wick и отскочил», не тормозя mid-settle.

        quiet=True — не логировать пустые mid-round проходы.
        """
        # Все open (как карточки): раньше limit=200 обрезал settle у «хвоста».
        opens = self.repo.list_trades(bot_id, status="open", limit=2000)
        if not opens:
            return
        symbols = sorted({t.symbol.upper() for t in opens})
        bar_sec = _timeframe_seconds(bot.settings.timeframe)
        risk = bot.settings.risk
        tf = bot.settings.timeframe
        # Только DB: без Bybit amend/close здесь (10001 zero position × N = минуты).
        # Биржу синхронизирует _scan_symbol с executor под http_lock.
        paper = PaperEngine(self.repo, None, log=self.log)
        closed_n = 0
        moved_n = 0
        wick_n = 0
        t0 = time.perf_counter()
        mark_by_sym: dict[str, float] = {}
        sym_set = set(symbols)
        try:
            for row in self.bybit.fetch_linear_tickers() or []:
                sym_u = str(row.get("symbol") or "").upper()
                if sym_u in sym_set:
                    px = float(row.get("last_price") or 0)
                    if px > 0:
                        mark_by_sym[sym_u] = px
        except Exception as exc:  # noqa: BLE001
            self.log(bot_id, f"fast settle tickers: {exc}", "warn")

        before_all: dict[str, tuple[float | None, bool]] = {
            t.id: (float(t.sl) if t.sl is not None else None, bool(t.sl_be_moved))
            for t in opens
        }

        def _note_closed(closed_batch, before: dict) -> None:
            nonlocal closed_n, moved_n
            for closed_t in closed_batch:
                closed_n += 1
                if closed_t.sl_be_moved and before.get(closed_t.id) and not before[closed_t.id][1]:
                    moved_n += 1
                self.log(
                    bot_id,
                    (
                        f"CLOSE {closed_t.symbol} {closed_t.side.upper()} · {closed_t.exit_reason} · "
                        f"pnl={closed_t.pnl_usdt}"
                    ),
                    "hit" if (closed_t.pnl_usdt or 0) >= 0 else "warn",
                )
                self.events.publish(bot_id, "trade_close", closed_t.model_dump())

        def _note_sl_moves(sym: str, before: dict) -> None:
            nonlocal moved_n
            for t in self.repo.list_trades(bot_id, status="open", symbol=sym):
                prev = before.get(t.id)
                if prev and t.sl_be_moved and not prev[1]:
                    moved_n += 1
                elif (
                    prev
                    and t.sl is not None
                    and prev[0] is not None
                    and float(t.sl) != float(prev[0])
                ):
                    moved_n += 1

        # Фаза 1 — ticker/mark: вооружить BE / закрыть если last уже за SL/TP.
        for sym in symbols:
            if self._state(bot_id).stop_event.is_set():
                break
            mark = float(mark_by_sym.get(sym) or 0)
            if mark <= 0:
                continue
            before = {
                t.id: before_all[t.id] for t in opens if t.symbol.upper() == sym
            }
            closed_batch = list(
                paper.settle_open(
                    bot_id,
                    sym,
                    mark,
                    int(time.time()),
                    risk=risk,
                    bar_seconds=bar_sec,
                    bars=None,
                )
            )
            _note_closed(closed_batch, before)
            _note_sl_moves(sym, before)

        # Фаза 2 — wick из RAM-хвоста (без REST). Ловит пробой high/low с отскоком,
        # который mark-фаза пропускает. Хвост короткий → mid-settle остаётся быстрым.
        _WICK_TAIL = 5
        still_open = self.repo.list_trades(bot_id, status="open", limit=2000)
        still_syms = sorted({t.symbol.upper() for t in still_open})
        before_wick = {
            t.id: (float(t.sl) if t.sl is not None else None, bool(t.sl_be_moved))
            for t in still_open
        }
        for sym in still_syms:
            if self._state(bot_id).stop_event.is_set():
                break
            # Только RAM / агрегация M1→TF; cold → skip (полный OHLC догонит scan commit).
            series, _src = self._series_hot(sym, str(tf), _WICK_TAIL)
            if not series:
                continue
            bars = [self._bar_dict(c) for c in series[-_WICK_TAIL:]]
            mark = float(mark_by_sym.get(sym) or 0)
            if mark <= 0 and bars:
                try:
                    mark = float(bars[-1].get("close") or 0)
                except (TypeError, ValueError):
                    mark = 0.0
            if mark <= 0:
                continue
            before = {
                t.id: before_wick[t.id]
                for t in still_open
                if t.symbol.upper() == sym and t.id in before_wick
            }
            closed_batch = list(
                paper.settle_open(
                    bot_id,
                    sym,
                    mark,
                    int(time.time()),
                    risk=risk,
                    bar_seconds=bar_sec,
                    bars=bars,
                )
            )
            if closed_batch:
                wick_n += len(closed_batch)
            _note_closed(closed_batch, before)
            _note_sl_moves(sym, before)

        ms = int((time.perf_counter() - t0) * 1000)
        if closed_n or moved_n or wick_n or (symbols and not quiet):
            self.log(
                bot_id,
                (
                    f"fast settle: {len(symbols)} симв. · closed={closed_n} · "
                    f"wick={wick_n} · sl_moved={moved_n} · {ms}ms"
                ),
                "hit" if (closed_n or moved_n) else "info",
            )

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
        # RdnScalp INP: ужесточаем turnover/change из rdn_common (max с universe)
        min_turn = float(u.min_turnover24h or 0)
        min_chg = 0.0
        strat = str(getattr(bot.settings, "strategy", "") or "")
        if strat.startswith("rdn_"):
            common = getattr(bot.settings, "rdn_common", None)
            if common is not None:
                c_turn = float(getattr(common, "min_turnover24h", 0) or 0)
                if c_turn > 0:
                    min_turn = max(min_turn, c_turn)
                min_chg = float(getattr(common, "min_change24h_pct", 0) or 0)
            # Сценарий может требовать ещё больший оборот (impulse_break)
            scen = getattr(bot.settings, strat, None)
            if scen is not None:
                s_turn = float(getattr(scen, "min_turnover24h", 0) or 0)
                if s_turn > 0:
                    min_turn = max(min_turn, s_turn)
        symbols = self.bybit.build_universe(
            top_n=u.top_n,
            min_turnover24h=min_turn,
            whitelist=u.whitelist,
            blacklist=u.blacklist,
            mode=u.mode.value,
            min_abs_change24h_pct=min_chg,
        )
        bot.scanned_symbols = symbols
        if not bot.selected_symbol and symbols:
            bot.selected_symbol = symbols[0]
        bot.last_error = None
        # Только runtime-поля: settings_json не трогаем (UI мог сохранить risk параллельно)
        self.repo.save_runtime(bot)
        st = self._state(bot_id)
        with st.lock:
            st.bybit_linear_total = linear_total
        chg_tag = f" · min_chg24h={min_chg:g}%" if min_chg > 0 else ""
        self.log(
            bot_id,
            (
                f"Universe: в скане {len(symbols)} пар · на Bybit linear USDT={linear_total} · "
                f"mode={u.mode.value} · top_n={u.top_n} · min_turn={min_turn}{chg_tag}"
            ),
            "info",
        )
        self._sync_ws_hub(symbols, bot.settings.timeframe)
        # Догон истории в фоне, чтобы следующие круги были cache-hit.
        need = 720 if str(getattr(bot.settings, "strategy", "") or "") == "strong_level" else 120
        self._kick_warm(symbols, bot.settings.timeframe, need)
        return symbols

    def _scan_round(
        self,
        bot_id: str,
        bot,
        symbols: list[str],
        st: BotScanState,
        strat: str,
        workers: int,
    ) -> tuple[int, int, int, dict[str, int]]:
        """Один круг. Тяжёлые стратегии — процессы; лёгкие — потоки поверх RAM."""
        if strat == "llm_analyst":
            return 0, 0, 0, {}
        if strat == "strong_level":
            return self._scan_round_strong_level(bot_id, bot, symbols, st)
        if strat == "impulse":
            return self._scan_round_impulse(bot_id, bot, symbols, st)
        # Strong Trend тоже в процессах: поток скана держал GIL, и страница графика
        # ждала секунды даже на файле в 1 КБ.
        if strat == "strong_trend_telegram":
            return self._scan_round_strong_trend(bot_id, bot, symbols, st)
        # RdnScalp: свечные сценарии в процессах; DOM (density/spoof/knife) — потоки
        # (book REST нельзя сериализовать дёшево пачкой без снимка в payload).
        if str(strat).startswith("rdn_"):
            from impulse_platform.strategies.rdn import rdn_needs_book

            if rdn_needs_book(strat):
                return self._scan_round_threads(bot_id, bot, symbols, st, workers)
            return self._scan_round_rdn(bot_id, bot, symbols, st)
        return self._scan_round_threads(bot_id, bot, symbols, st, workers)

    def _note_progress(self, st: BotScanState, done: int) -> None:
        with st.lock:
            st.progress_done = done

    def _scan_round_threads(
        self,
        bot_id: str,
        bot,
        symbols: list[str],
        st: BotScanState,
        workers: int,
    ) -> tuple[int, int, int, dict[str, int]]:
        hits_total = 0
        errors = 0
        done = 0
        src_counts: dict[str, int] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {
                pool.submit(self._scan_symbol, bot_id, sym, bot): sym for sym in symbols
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
                self._note_progress(st, done)
        return hits_total, errors, done, src_counts

    def _commit_ready(
        self,
        bot,
        bot_id: str,
        ready: list[tuple],
        results: dict[str, dict],
        st: BotScanState,
    ) -> tuple[int, int, dict[str, int]]:
        """ready: (symbol, series, src). Коммит в потоке сканера, не в воркере."""
        hits = 0
        errors = 0
        src_counts: dict[str, int] = {}
        ops = dict(bot.settings.impulse or {})
        done = 0
        for sym, series, src in ready:
            src_counts[src] = src_counts.get(src, 0) + 1
            done += 1
            result = results.get(sym)
            if result is None:
                errors += 1
                src_counts["error"] = src_counts.get("error", 0) + 1
                continue
            try:
                n, _ = self._commit_scan_result(
                    bot, bot_id, sym, series, src, time.perf_counter(), result, ops
                )
                hits += n
            except Exception as exc:  # noqa: BLE001
                errors += 1
                self.log(bot_id, f"{sym}: ошибка — {exc}", "error")
            self._note_progress(st, done)
        return hits, errors, src_counts

    def _scan_round_strong_level(
        self, bot_id: str, bot, symbols: list[str], st: BotScanState
    ) -> tuple[int, int, int, dict[str, int]]:
        from impulse_platform.scan_jobs import analyze_strong_level_batch

        sl_cfg = dict(bot.settings.strong_level or {})
        min_bars = max(200, int(sl_cfg.get("min_closed_bars") or 200))
        # 12 часов M1 хватает на M5×120 и H1×12 (как h1_take на старой).
        need = max(400, min(1500, min_bars + 320))
        tf = bot.settings.timeframe
        ready: list[tuple] = []
        payloads: list[dict] = []
        src_counts: dict[str, int] = {}
        cold = 0
        for sym in symbols:
            if st.stop_event.is_set():
                break
            series, src = self._series_hot(sym, tf, need)
            if len(series) < min(80, min_bars // 2):
                cold += 1
                src_counts["cold"] = src_counts.get("cold", 0) + 1
                continue
            # Кортежи легче dict для pickle в процессы (M5/M15/H1 считаются там).
            m1 = [
                (int(c.time), float(c.open), float(c.high), float(c.low), float(c.close), float(getattr(c, "volume", 0) or 0))
                for c in series[-need:]
            ]
            ready.append((sym, series, src))
            payloads.append({"symbol": sym, "m1": m1, "cfg": sl_cfg})
            # Отдаём GIL: иначе снимок 200 рядов блокирует отдачу статики и свечей.
            time.sleep(0)
        if cold:
            self.log(bot_id, f"Strong Level: cold={cold} (warm в фоне, круг их не ждёт)", "info")
        if not payloads:
            return 0, 0, cold, src_counts
        pool, nproc = self._cpu_pool()
        chunk = max(1, (len(payloads) + nproc - 1) // nproc)
        futs = []
        for i in range(0, len(payloads), chunk):
            futs.append(pool.submit(analyze_strong_level_batch, payloads[i : i + chunk]))
        results: dict[str, dict] = {}
        errors = 0
        for fut in as_completed(futs):
            try:
                for sym, result in fut.result():
                    results[sym] = result
            except Exception as exc:  # noqa: BLE001
                errors += 1
                self.log(bot_id, f"Strong Level shard: {exc}", "error")
        hits, err2, src2 = self._commit_ready(bot, bot_id, ready, results, st)
        if cold:
            src2 = {**src2, "cold": cold}
        return hits, errors + err2, cold + len(ready), src2

    def _scan_round_impulse(
        self, bot_id: str, bot, symbols: list[str], st: BotScanState
    ) -> tuple[int, int, int, dict[str, int]]:
        from impulse_platform.scan_jobs import analyze_impulse_batch

        limit = int(bot.settings.impulse.get("count") or 400)
        impulse_cfg = merge_impulse_config(
            {
                **bot.settings.impulse,
                "entry_side_mode": bot.settings.entry_side_mode.value,
                "lvl_filter": bot.settings.lvl_filter,
                "max_enabled": bot.settings.max_enabled,
            }
        )
        takes = {str(k): int(v) for k, v in cfg.mtf_take_map(impulse_cfg).items()}
        tf = bot.settings.timeframe
        ready: list[tuple] = []
        payloads: list[dict] = []
        src_counts: dict[str, int] = {}
        cold = 0
        for sym in symbols:
            if st.stop_event.is_set():
                break
            series, src = self._series_hot(sym, tf, limit)
            if len(series) < 50:
                cold += 1
                src_counts["cold"] = src_counts.get("cold", 0) + 1
                continue
            rows = [self._bar_dict(c) for c in series]
            mtf = self._mtf_from_m1(series, takes) if takes else {}
            ready.append((sym, series, src))
            payloads.append(
                {
                    "symbol": sym,
                    "closed": rows[:-1],
                    "partial": rows[-1],
                    "mtf": mtf,
                    "cfg": impulse_cfg,
                    "bot_id": bot_id,
                }
            )
            time.sleep(0)
        if cold:
            self.log(bot_id, f"Impulse: cold={cold} (warm в фоне)", "info")
        if not payloads:
            return 0, 0, cold, src_counts
        pool, nproc = self._cpu_pool()
        chunk = max(1, (len(payloads) + nproc - 1) // nproc)
        futs = [
            pool.submit(analyze_impulse_batch, payloads[i : i + chunk])
            for i in range(0, len(payloads), chunk)
        ]
        results: dict[str, dict] = {}
        errors = 0
        for fut in as_completed(futs):
            try:
                for sym, result in fut.result():
                    results[sym] = result
            except Exception as exc:  # noqa: BLE001
                errors += 1
                self.log(bot_id, f"Impulse shard: {exc}", "error")
        hits, err2, src2 = self._commit_ready(bot, bot_id, ready, results, st)
        if cold:
            src2 = {**src2, "cold": cold}
        return hits, errors + err2, cold + len(ready), src2

    def _scan_round_strong_trend(
        self, bot_id: str, bot, symbols: list[str], st: BotScanState
    ) -> tuple[int, int, int, dict[str, int]]:
        """Strong Trend в процессах. Parent только копирует короткий хвост и ждёт."""
        from impulse_platform.scan_jobs import analyze_strong_trend_batch

        st_cfg = dict(bot.settings.strong_trend_telegram or {})
        streak = max(2, int(st_cfg.get("streak_len") or 6))
        ma_len = int(st_cfg.get("pullback_ma_length") or 0)
        need = max(80, streak + 40, ma_len + 20)
        min_bars = max(20, streak + 5)
        tf = bot.settings.timeframe
        ready: list[tuple] = []
        payloads: list[dict] = []
        src_counts: dict[str, int] = {}
        cold = 0
        for sym in symbols:
            if st.stop_event.is_set():
                break
            series, src = self._series_hot(sym, tf, need)
            if len(series) < min_bars:
                cold += 1
                src_counts["cold"] = src_counts.get("cold", 0) + 1
                continue
            bars = [
                (
                    int(c.time),
                    float(c.open),
                    float(c.high),
                    float(c.low),
                    float(c.close),
                    float(getattr(c, "volume", 0) or 0),
                )
                for c in series[-need:]
            ]
            ready.append((sym, series, src))
            payloads.append({"symbol": sym, "bars": bars, "cfg": st_cfg})
            time.sleep(0)
        if cold:
            self.log(bot_id, f"Strong Trend: cold={cold} (warm в фоне)", "info")
        if not payloads:
            return 0, 0, cold, src_counts
        pool, nproc = self._cpu_pool()
        chunk = max(1, (len(payloads) + nproc - 1) // nproc)
        futs = [
            pool.submit(analyze_strong_trend_batch, payloads[i : i + chunk])
            for i in range(0, len(payloads), chunk)
        ]
        results: dict[str, dict] = {}
        errors = 0
        for fut in as_completed(futs):
            try:
                for sym, result in fut.result():
                    results[sym] = result
            except Exception as exc:  # noqa: BLE001
                errors += 1
                self.log(bot_id, f"Strong Trend shard: {exc}", "error")
        hits, err2, src2 = self._commit_ready(bot, bot_id, ready, results, st)
        if cold:
            src2 = {**src2, "cold": cold}
        return hits, errors + err2, cold + len(ready), src2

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
        if str(timeframe) != "1" and tf_sec >= 60 and tf_sec % 60 == 0:
            # 5m/15m/1h не качаем и не пишем: тот же M1-ряд, сложенный в бакеты.
            ratio = tf_sec // 60
            m1_need = min(int(self.candles.maxlen), max(int(need) * ratio, ratio * 2))
            m1, src = self._ensure_series(symbol, "1", max(50, m1_need))
            from impulse_platform.marketdata.m1_book import aggregate_candles

            agg = aggregate_candles(m1, tf_sec)
            return (agg[-need:] if len(agg) > need else agg), src
        fresh_sec = tf_sec * _CACHE_FRESH_FACTOR

        # 1) RAM (в т.ч. прогретая WS)
        series = self.candles.get_series(symbol, timeframe)
        if self._is_fresh(series, timeframe, need):
            self._poke_m1_heal(symbol, timeframe, series)
            return series[-need:], "cache"

        # 2) Feather → RAM (история между рестартами; хвост всё равно догоним REST/WS)
        if self.archive is not None:
            # В RAM только горячее окно, не весь диск (архив может быть 14 суток M1).
            disk = self.archive.load(symbol, timeframe, limit=max(need, self.candles.maxlen))
            if disk:
                series = merge_candles(series, disk, self.candles.maxlen)
                self.candles.set_series(symbol, timeframe, series)
                # После рестарта feather почти всегда «устарел» на минуты — ниже rest_inc.
                if self._is_fresh(series, timeframe, need):
                    self._poke_m1_heal(symbol, timeframe, series)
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
        self._poke_m1_heal(symbol, timeframe, series)
        return series[-need:] if series else series, src

    def _poke_m1_heal(self, symbol: str, timeframe: str, series: list) -> None:
        """Если в хвосте M1 дыра — поставить символ в фоновый догон. Круг скана не ждёт."""
        if str(timeframe) != "1" or not series:
            return
        cb = getattr(self, "on_m1_watch", None)
        if cb is None:
            return
        from impulse_platform.marketdata.m1_book import heal_window

        times = [int(c.time) for c in series[-500:]]
        if heal_window(times, int(time.time())) is None:
            return
        try:
            cb([symbol])
        except Exception:  # noqa: BLE001
            pass

    def _maybe_telegram(
        self,
        bot,
        hit: BotSignal | ImpulseSignal,
        series: list,
        *,
        book: dict | None = None,
    ) -> None:
        """HIT → Telegram всем recipients (primary + subscribers), как на platform.

        Если есть running llm_analyst — вешаем inline-кнопку «Доп. анализ нейросетью».
        book — снимок стакана на момент HIT (для PNG с аннотациями триггера).
        """
        imp = bot.settings.impulse or {}
        if not imp.get("telegram_enabled"):
            return
        from impulse_platform.notify.telegram import TelegramNotifier

        tg = TelegramNotifier.from_impulse_cfg(imp)
        if not tg.enabled:
            return
        candles = [c.model_dump() if hasattr(c, "model_dump") else c for c in series[-60:]]
        # Если book не передали (свечные rdn / impulse) — подтянем REST-снимок для картинки
        book_use = book
        if book_use is None and bool(imp.get("telegram_send_chart", True)):
            try:
                book_use = self.bybit.fetch_orderbook(
                    str(getattr(hit, "symbol", "") or ""), limit=50
                )
            except Exception:  # noqa: BLE001
                book_use = None
        # Inline LLM-кнопка: явный telegram_analyst_bot_id или первый running аналитик
        reply_markup = None
        if imp.get("telegram_analyst_llm_enabled") is not False:
            try:
                from impulse_platform.llm_analyst.hybrid import (
                    resolve_analyst_for_telegram_button,
                )
                from impulse_platform.llm_analyst.telegram_btn import (
                    inline_keyboard_for_source,
                )

                analyst = resolve_analyst_for_telegram_button(self.repo, bot)
                if analyst is not None:
                    reply_markup = inline_keyboard_for_source(
                        analyst.id, str(getattr(hit, "symbol", "") or "")
                    )
            except Exception:  # noqa: BLE001
                reply_markup = None
        tg.send_signal(
            hit,
            candles=candles,
            book=book_use,
            send_chart=bool(imp.get("telegram_send_chart", True)),
            chart_candles=int(imp.get("telegram_chart_candles") or 50),
            reply_markup=reply_markup,
        )

    def _maybe_hybrid_llm(
        self, bot, hit: BotSignal | ImpulseSignal, series: list
    ) -> None:
        """После HIT source-бота — фоновый гибрид на llm_analyst (если настроен)."""
        from impulse_platform.llm_analyst.hybrid import maybe_dispatch_hybrid

        candles = [
            c.model_dump() if hasattr(c, "model_dump") else c for c in series[-120:]
        ]
        maybe_dispatch_hybrid(
            repo=self.repo,
            scanner=self,
            source_bot=bot,
            hit=hit,
            candles=candles,
        )

    def _load_mtf(self, symbol: str, impulse_cfg: dict) -> dict[str, list[dict]]:
        """M5/M15/M30 из уже лежащей M1. Отдельный REST на каждый ТФ не нужен."""
        takes = cfg.mtf_take_map(impulse_cfg)
        m1 = self.candles.get_series(symbol, "1")
        if len(m1) < 60:
            try:
                m1, _src = self._ensure_series(symbol, "1", 400)
            except Exception:  # noqa: BLE001
                m1 = []
        folded = self._mtf_from_m1(m1, {str(k): int(v) for k, v in takes.items()})
        return {str(k): v for k, v in folded.items()}

    def _scan_symbol(self, bot_id: str, symbol: str, bot=None) -> tuple[int, str]:
        """Один символ. bot уже снят на круг — без MySQL на пару."""
        st = self._state(bot_id)
        if st.stop_event.is_set():
            return 0, "skip"
        st.current_symbol = symbol
        if bot is None:
            bot = self.repo.get(bot_id)
        if bot is None or bot.status != "running":
            return 0, "skip"

        t0 = time.perf_counter()
        strategy = str(getattr(bot.settings, "strategy", None) or "impulse")
        # LLM-аналитик не сканирует пары: анализ по API / Telegram / гибриду.
        if strategy == "llm_analyst":
            return 0, "skip"
        # Strong Trend Telegram: только N одноцветных M1. Без Impulse-профилей, LVL, MAX, HTF.
        if strategy == "strong_trend_telegram":
            return self._scan_symbol_strong_trend(bot_id, bot, symbol, t0)
        # Strong Level: DGT+SMC уровни. Без Impulse-профилей / LVL / MAX / merge_impulse_config.
        if strategy == "strong_level":
            return self._scan_symbol_strong_level(bot_id, bot, symbol, t0)
        if strategy.startswith("rdn_"):
            return self._scan_symbol_rdn(bot_id, bot, symbol, t0)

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
        # HTF для LVL Impulse — отдельные серии
        mtf = self._load_mtf(symbol, impulse_cfg)
        result = analyze_symbol(
            symbol,
            closed,
            partial,
            impulse_cfg,
            mtf=mtf,
            bot_id=bot_id,
        )
        return self._commit_scan_result(
            bot, bot_id, symbol, series, src, t0, result, impulse_cfg
        )

    def _scan_symbol_strong_level(
        self, bot_id: str, bot, symbol: str, t0: float
    ) -> tuple[int, str]:
        """Strong Level: уровни DGT+SMC на M1 + M5/M15/H1. Без Impulse-профилей."""
        from impulse_platform.strategies.strong_level import analyze_strong_level

        sl_cfg = dict(bot.settings.strong_level or {})
        min_bars = max(200, int(sl_cfg.get("min_closed_bars") or 200))
        # Окно под DGT lookback (~360) + запас; impulse.count не используем.
        need = max(400, min_bars + 40)
        series, src = self._ensure_series(symbol, bot.settings.timeframe, need)
        if len(series) < min(50, min_bars // 2):
            self.log(bot_id, f"{symbol}: мало свечей ({len(series)}) · {src}", "warn")
            return 0, src
        closed = [c.model_dump() for c in series[:-1]]
        partial = series[-1].model_dump()
        # M5/M15/H1 из той же M1, без отдельных файлов и запросов.
        m1_series = self.candles.get_series(symbol, "1") or series
        mtf = self._mtf_from_m1(m1_series, {"5": 120, "15": 80, "60": 60})
        result = analyze_strong_level(
            symbol,
            closed,
            partial,
            mtf=mtf,
            cfg=sl_cfg,
        )
        # Occupancy/Telegram — ops-ключи из impulse; алгоритм Impulse сюда не идёт.
        ops_cfg = dict(bot.settings.impulse or {})
        return self._commit_scan_result(
            bot, bot_id, symbol, series, src, t0, result, ops_cfg
        )

    def _scan_round_rdn(
        self, bot_id: str, bot, symbols: list[str], st: BotScanState
    ) -> tuple[int, int, int, dict[str, int]]:
        """Свечные Rdn-сценарии в process pool (без book REST в воркере)."""
        from impulse_platform.scan_jobs import analyze_rdn_batch
        from impulse_platform.strategies.rdn import settings_blob_for

        strat = str(bot.settings.strategy or "")
        cfg = settings_blob_for(bot.settings, strat)
        need = 120
        payloads: list[dict] = []
        src_counts: dict[str, int] = {}
        for sym in symbols:
            if st.stop_event.is_set():
                break
            series, src = self._series_hot(sym, bot.settings.timeframe, need)
            src_counts[src] = src_counts.get(src, 0) + 1
            if len(series) < 40:
                continue
            payloads.append(
                {
                    "symbol": sym,
                    "bars": [self._bar_tuple(c) for c in series],
                    "strategy": strat,
                    "cfg": cfg,
                }
            )
        hits_total = 0
        errors = 0
        done = 0
        if not payloads:
            return 0, 0, len(symbols), src_counts
        pool, _nworkers = self._cpu_pool()
        chunk = max(1, (len(payloads) + 3) // 4)
        futs = []
        for i in range(0, len(payloads), chunk):
            futs.append(pool.submit(analyze_rdn_batch, payloads[i : i + chunk]))
        ops_cfg = dict(bot.settings.impulse or {})
        for fut in futs:
            try:
                batch = fut.result()
            except Exception as exc:  # noqa: BLE001
                self.log(bot_id, f"Rdn shard: {exc}", "error")
                errors += 1
                continue
            for sym, result in batch:
                done += 1
                self._note_progress(st, done)
                try:
                    series, src = self._series_hot(sym, bot.settings.timeframe, need)
                    n, _ = self._commit_scan_result(
                        bot, bot_id, sym, series, src, time.perf_counter(), result, ops_cfg
                    )
                    hits_total += n
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    self.log(bot_id, f"{sym}: rdn commit {exc}", "error")
        return hits_total, errors, done, src_counts

    def _scan_symbol_rdn(self, bot_id: str, bot, symbol: str, t0: float) -> tuple[int, str]:
        """Один символ RdnScalp: свечи + опционально REST orderbook."""
        from impulse_platform.strategies.rdn import (
            analyze_rdn,
            rdn_needs_book,
            settings_blob_for,
        )

        strat = str(bot.settings.strategy or "")
        cfg = settings_blob_for(bot.settings, strat)
        need = 120
        series, src = self._ensure_series(symbol, bot.settings.timeframe, need)
        if len(series) < 30:
            self.log(bot_id, f"{symbol}: мало свечей ({len(series)}) · {src}", "warn")
            return 0, src
        closed = [self._bar_dict(c) for c in series[:-1]]
        partial = self._bar_dict(series[-1])
        book = None
        if rdn_needs_book(strat):
            try:
                depth = int(cfg.get("book_depth") or 50)
                book = self.bybit.fetch_orderbook(symbol, limit=depth)
            except Exception as exc:  # noqa: BLE001
                self.log(bot_id, f"{symbol}: orderbook {exc}", "warn")
                book = None
        move24h = None
        try:
            # Грубая оценка хода по окну баров (для knife)
            if closed and float(closed[0].get("close") or 0) > 0:
                move24h = (
                    (float(partial.get("close") or 0) - float(closed[0]["close"]))
                    / float(closed[0]["close"])
                    * 100.0
                )
        except Exception:  # noqa: BLE001
            move24h = None
        # Density eat-exit: стену разъели → закрыть open rdn_density по символу
        if strat == "rdn_density" and book:
            try:
                self._rdn_density_eat_exit(bot_id, bot, symbol, book, cfg)
            except Exception as exc:  # noqa: BLE001
                self.log(bot_id, f"{symbol}: density eat-exit {exc}", "warn")
        result = analyze_rdn(
            symbol,
            closed,
            partial,
            strategy=strat,
            cfg=cfg,
            book=book,
            move24h_pct=move24h,
        )
        ops_cfg = dict(bot.settings.impulse or {})
        return self._commit_scan_result(
            bot, bot_id, symbol, series, src, t0, result, ops_cfg, book=book
        )

    def _rdn_density_eat_exit(
        self,
        bot_id: str,
        bot,
        symbol: str,
        book: dict,
        cfg: dict,
    ) -> None:
        """Если плотность у open rdn_density-сделки съедена — закрыть по mid."""
        from impulse_platform.strategies.rdn.common import find_walls, level_px_sz

        open_trades = [
            t
            for t in self.repo.list_trades(bot_id, status="open", symbol=symbol)
            if str(t.strategy_id or "") == "rdn_density"
        ]
        if not open_trades:
            return
        eat_ratio = float(cfg.get("eat_exit_ratio") or 0.45)
        mult = float(cfg.get("wall_vs_median_mult") or 10.0)
        depth = int(cfg.get("book_depth") or 50)
        walls = find_walls(book, mult=max(2.0, mult * 0.35), depth=depth)
        # Нет заметных стен → считаем плотность съеденной
        wall_gone = not walls
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        bb = level_px_sz(bids[0])[0] if bids else 0.0
        ba = level_px_sz(asks[0])[0] if asks else 0.0
        mid = (bb + ba) / 2.0 if bb > 0 and ba > 0 else float(open_trades[0].entry_price or 0)
        if mid <= 0:
            return
        paper = PaperEngine(self.repo, self._executor_for(bot), log=self.log)
        for t in open_trades:
            # В label вида "wall bid 99.96" — цена стены; если стены рядом нет — выход
            should_exit = wall_gone
            if not should_exit and walls:
                # Стена всё ещё крупная → держим; иначе съели ниже eat_ratio*median-порога
                best = walls[0]
                # vs_median упал относительно порога входа — мягкий выход
                if float(best.get("vs_median") or 0) < mult * eat_ratio:
                    should_exit = True
            if not should_exit:
                continue
            # Прямой _close с причиной density_eat (не manual)
            closed_t = paper._close(t, mid, "density_eat")
            self.log(
                bot_id,
                f"CLOSE {closed_t.symbol} {closed_t.side.upper()} · density_eat · pnl={closed_t.pnl_usdt}",
                "hit" if (closed_t.pnl_usdt or 0) >= 0 else "warn",
            )
            self.events.publish(bot_id, "trade_close", closed_t.model_dump())
            st = self._state(bot_id)
            still = self.repo.list_trades(bot_id, status="open", symbol=symbol, limit=5)
            if not still:
                with st.lock:
                    st.open_symbols.discard(str(symbol or "").upper())

    def _bar_tuple(self, c) -> tuple:
        """Компактный бар для process payload."""
        if isinstance(c, dict):
            return (
                int(c.get("time") or 0),
                float(c.get("open") or 0),
                float(c.get("high") or 0),
                float(c.get("low") or 0),
                float(c.get("close") or 0),
                float(c.get("volume") or 0),
            )
        return (
            int(c.time),
            float(c.open),
            float(c.high),
            float(c.low),
            float(c.close),
            float(getattr(c, "volume", 0) or 0),
        )

    def _scan_symbol_strong_trend(
        self, bot_id: str, bot, symbol: str, t0: float
    ) -> tuple[int, str]:
        """Только Strong Trend: N одноцветных M1, без Impulse MTF/профилей."""
        from impulse_platform.strategies.strong_trend_telegram import (
            analyze_strong_trend_telegram,
        )

        st_cfg = dict(bot.settings.strong_trend_telegram or {})
        streak = max(2, int(st_cfg.get("streak_len") or 6))
        ma_len = int(st_cfg.get("pullback_ma_length") or 0)
        # Окно под streak + MA pullback; Impulse count=400 не тянем.
        need = max(80, streak + 40, ma_len + 20)
        series, src = self._series_hot(symbol, bot.settings.timeframe, need)
        min_bars = max(20, streak + 5)
        if len(series) < min_bars:
            return 0, "cold"
        closed = [self._bar_dict(c) for c in series[:-1]]
        partial = self._bar_dict(series[-1])
        result = analyze_strong_trend_telegram(
            symbol,
            closed,
            partial,
            cfg=st_cfg,
        )
        # Occupancy/Telegram читают ключи из impulse-dict, алгоритм Impulse сюда не идёт.
        ops_cfg = dict(bot.settings.impulse or {})
        return self._commit_scan_result(
            bot, bot_id, symbol, series, src, t0, result, ops_cfg
        )

    def _commit_scan_result(
        self,
        bot,
        bot_id: str,
        symbol: str,
        series: list,
        src: str,
        t0: float,
        result: dict,
        impulse_cfg: dict,
        *,
        book: dict | None = None,
    ) -> tuple[int, str]:
        """Settlement + alerts + paper после любой стратегии.

        book — опциональный снимок стакана на HIT (Rdn density/knife/spoof).
        """
        partial = series[-1].model_dump() if series else {}
        ms = int((time.perf_counter() - t0) * 1000)
        bar_sec = _timeframe_seconds(bot.settings.timeframe)
        risk = bot.settings.risk
        last_price = float(partial.get("close") or 0)
        last_bar = int(partial.get("time") or 0)

        st = self._state(bot_id)
        sym_u = str(symbol or "").upper()
        # Settle только если по символу есть open — иначе 830× OHLC+list_trades.
        has_open = sym_u in st.open_symbols
        if has_open:
            ohlc_bars = [self._bar_dict(c) for c in (series or [])]
            paper_settle = PaperEngine(self.repo, None, log=self.log)
            for closed_t in paper_settle.settle_open(
                bot_id,
                symbol,
                last_price,
                last_bar,
                risk=risk,
                bar_seconds=bar_sec,
                bars=ohlc_bars,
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
                if closed_t.status == "closed":
                    # Если сделок по символу больше нет — снимем из open set.
                    still = self.repo.list_trades(
                        bot_id, status="open", symbol=symbol, limit=5
                    )
                    if not still:
                        with st.lock:
                            st.open_symbols.discard(sym_u)

        alerts: list[BotSignal | ImpulseSignal] = list(result.get("alerts") or [])
        paper_sig: BotSignal | ImpulseSignal | None = result.get("paper")
        new_hits = 0
        # Executor и PaperEngine — только если есть сигнал или открытие.
        paper = None
        if alerts or paper_sig is not None:
            paper = PaperEngine(self.repo, self._executor_for(bot), log=self.log)

        for hit in alerts:
            if paper is None or not paper.can_alert(bot_id, symbol, impulse_cfg):
                self.log(bot_id, f"{symbol}: alert blocked by occupancy", "info")
                break
            if not self.repo.append_signal(bot_id, hit):
                continue
            new_hits += 1
            prev_tag = " prev" if getattr(hit, "is_prev", False) else ""
            color = getattr(hit, "color", None) or getattr(hit, "signal_type", "") or ""
            self.log(
                bot_id,
                (
                    f"HIT {symbol} {hit.side.upper()} · {hit.label or hit.strategy_id}{prev_tag} · "
                    f"{color} · conf={float(getattr(hit, 'confidence', 0) or 0):.2f} · "
                    f"bar={hit.signal_timestamp} · close={hit.close} · {ms}ms · {src}"
                ),
                "hit",
            )
            self.events.publish(bot_id, "signal", hit.model_dump())
            # Telegram (если включён в impulse-конфиге) + опциональная LLM-кнопка
            try:
                self._maybe_telegram(bot, hit, series, book=book)
            except Exception:  # noqa: BLE001
                pass
            # Гибрид: HIT → running llm_analyst с hybrid_source_bot_id=этот бот
            try:
                self._maybe_hybrid_llm(bot, hit, series)
            except Exception:  # noqa: BLE001
                pass

        # Paper trade — один на paper-сигнал (если риск позволяет)
        if paper_sig is not None:
            # Rdn: stake_scale / leverage_cap / wave1 (two_wave) из настроек сценария
            risk_use = risk
            strat_now = str(getattr(bot.settings, "strategy", "") or "")
            if strat_now.startswith("rdn_"):
                try:
                    from impulse_platform.strategies.rdn import settings_blob_for

                    rcfg = settings_blob_for(bot.settings, strat_now)
                    scale = float(rcfg.get("stake_scale") or 1.0)
                    if (
                        getattr(paper_sig, "wave", None) == "1"
                        and rcfg.get("two_wave_exit")
                        and rcfg.get("wave1_fraction") is not None
                    ):
                        scale *= float(rcfg.get("wave1_fraction") or 0.5)
                    lev_cap = int(rcfg.get("leverage_cap") or 0)
                    if (scale > 0 and abs(scale - 1.0) > 1e-9) or lev_cap > 0:
                        risk_use = risk.model_copy(deep=True)
                        if scale > 0 and abs(scale - 1.0) > 1e-9:
                            risk_use.stake_usdt = max(1.0, float(risk.stake_usdt) * scale)
                        if lev_cap > 0:
                            risk_use.leverage = max(1, min(int(risk.leverage), lev_cap))
                except Exception:  # noqa: BLE001
                    risk_use = risk
            ok, why = paper.can_open(bot_id, symbol, impulse_cfg, risk_use) if paper else (False, "no paper")
            if ok:
                trade = paper.open_from_signal(
                    bot_id,
                    paper_sig,
                    mode=bot.settings.trading_mode,
                    risk=risk_use,
                    bar_seconds=bar_sec,
                )
                if trade is not None:
                    with st.lock:
                        st.open_symbols.add(str(trade.symbol or "").upper())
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

        # «пусто» — раз в 50 пар или если символ тормозил (>50ms), иначе lock-spam.
        if new_hits == 0 and not alerts:
            with st.lock:
                st.empty_log_n += 1
                n_empty = st.empty_log_n
            if ms >= 50 or n_empty % 50 == 1:
                self.log(
                    bot_id,
                    f"{symbol}: пусто · bars={len(series)} · {ms}ms · {src}",
                    "info",
                )
        return new_hits, src
