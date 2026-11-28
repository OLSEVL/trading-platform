# Performance — rdnscalp_strategies_beginner.html

## После добавления анимаций

| Метрика | Значение |
|---------|----------|
| Размер HTML | ~88 KB (автономные стили + 10 SVG-карточек) |
| JS контроллер | `rdnscalp_strategy_anim.js` ~6 KB |
| HTTP TTFB (localhost) | ~8 ms |
| FCP (Lighthouse) | ~1.7 s |
| TBT | ~140 ms |
| CLS | ~0.008 |
| Карточек анимации | **10** (все `data-anim-ready` после boot) |
| Внешние CSS/шрифты | нет |

## Проверка анимации (CDP)

- `body[data-entry-anim-js=1]` после загрузки
- Клик ▶ → `is-step-1` → через ~2.4s `is-step-2`, подпись и индикатор обновляются
- Паттерн идентичен `platform/.../sweep_raid_strategy_anim.js`

Скриншот секции: `preview_anim.png`
