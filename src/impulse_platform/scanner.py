"""Фоновый continuous-scan ботов + кольцевой лог для UI.

Start раньше только ставил status=running — реального обхода пар не было.
Этот модуль крутит цикл по universe, пишет шаги в log ring, отдаёт хвост в API.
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

from impulse_platform.domain import ImpulseSignal
from impulse_platform.impulse.config import merge_impulse_config
from impulse_platform.impulse.strategy import analyze_bar
from impulse_platform.settings import get_settings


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


class BotScannerManager:
    """
    Менеджер фоновых потоков скана.
    deps: repo, bybit, candles — те же объекты, что в app.state.
    """

    def __init__(self, repo, bybit, candles) -> None:
        self.repo = repo
        self.bybit = bybit
        self.candles = candles
        self._bots: dict[str, BotScanState] = {}
        self._lock = threading.Lock()
        # Персист метрик круга: после рестарта uvicorn карточка сразу показывает last sec/pps
        self._metrics_dir = Path(get_settings().db_path).resolve().parent / "scan_metrics"
        self._metrics_dir.mkdir(parents=True, exist_ok=True)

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

    def _save_metrics(self, bot_id: str, st: BotScanState) -> None:
        payload = {
            "round": st.round_no,
            "sec": st.last_round_sec,
            "pairs": st.last_round_pairs,
            "done": st.last_round_done,
            "pps": st.last_round_pps,
            "bybit_linear_total": st.bybit_linear_total,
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
        self.log(bot_id, "Scanner: поток запущен", "info")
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

                st.round_no += 1
                s = bot.settings
                workers = max(1, min(int(s.scan_workers or 1), 8))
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
                            n = fut.result()
                            hits_total += n
                            done += 1
                        except Exception as exc:  # noqa: BLE001
                            errors += 1
                            done += 1
                            self.log(bot_id, f"{sym}: ошибка — {exc}", "error")
                        with st.lock:
                            st.progress_done = done

                # Только метрики/лог — алгоритм хитов не меняем
                elapsed = time.perf_counter() - t_round
                pps = (done / elapsed) if elapsed > 0 else 0.0
                with st.lock:
                    st.last_round_sec = elapsed
                    st.last_round_pairs = len(symbols)
                    st.last_round_done = done
                    st.last_round_pps = pps
                    st.round_t0 = None
                    st.progress_done = 0
                    st.progress_total = 0
                self._save_metrics(bot_id, st)

                self.log(
                    bot_id,
                    (
                        f"Круг #{st.round_no} готов за {elapsed:.1f}s: "
                        f"обработано {done}/{len(symbols)} · "
                        f"{pps:.1f} пар/с · сигналов={hits_total}, ошибок={errors}"
                    ),
                    "hit" if hits_total else "info",
                )

                # Пауза между кругами — не долбим Bybit REST без передышки.
                for _ in range(20):  # ~2 сек с шагом 0.1, чтобы Stop реагировал быстро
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
        return symbols

    def _scan_symbol(self, bot_id: str, symbol: str) -> int:
        """Один символ: REST klines → Impulse analyze_bar → лог + recent_signals."""
        st = self._state(bot_id)
        if st.stop_event.is_set():
            return 0
        st.current_symbol = symbol
        bot = self.repo.get(bot_id)
        if bot is None or bot.status != "running":
            return 0

        t0 = time.perf_counter()
        limit = int(bot.settings.impulse.get("count") or 400)
        series = self.bybit.fetch_klines(symbol, interval=bot.settings.timeframe, limit=limit)
        self.candles.set_series(symbol, bot.settings.timeframe, series)
        if len(series) < 50:
            self.log(bot_id, f"{symbol}: мало свечей ({len(series)})", "warn")
            return 0

        closed = [c.model_dump() for c in series[:-1]]
        eval_candle = series[-1].model_dump()
        impulse_cfg = merge_impulse_config(
            {
                **bot.settings.impulse,
                "entry_side_mode": bot.settings.entry_side_mode.value,
                "lvl_filter": bot.settings.lvl_filter,
                "max_enabled": bot.settings.max_enabled,
            }
        )
        hits = analyze_bar(symbol, closed, eval_candle, impulse_cfg, mtf={}, all_hits=True)
        assert isinstance(hits, list)
        ms = int((time.perf_counter() - t0) * 1000)

        if hits:
            for hit in hits:
                assert isinstance(hit, ImpulseSignal)
                self.repo.append_signal(bot_id, hit)
                self.log(
                    bot_id,
                    (
                        f"HIT {symbol} {hit.side.upper()} · {hit.label or hit.strategy_id} · "
                        f"{hit.color} · close={hit.close} · {ms}ms"
                    ),
                    "hit",
                )
        else:
            # Краткий шаг: пара просмотрена, сигнала нет (как progress в platform).
            self.log(bot_id, f"{symbol}: пусто · bars={len(series)} · {ms}ms", "info")
        return len(hits)
