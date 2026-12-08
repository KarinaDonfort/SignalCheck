# План перевірки — ПР19

## Мета

План перевіряє обіцянки паспорта окремо за принципом: те, що робить звичайний
код, перевіряється детермінованим pytest; те, що залежить від моделі —
синтетичним eval-набором; суддя не використовується, бо поля сценарію перевіряються
кодом і структурною схемою.

## Матриця обіцянки / перевірки

| Обіцянка паспорта / ризик | Спосіб перевірки | Де лежить |
|---|---|---|
| Вхід приймає лише 12–5000 символів; порожній, довгий і невидимий ввід відхиляється | pytest API/validation | `tests/contract/test_api_contract.py`, `tests/validation/test_structured_output.py` |
| Кожен маршрут повертає очікувану форму і статус; помилки є стандартизованими | pytest + OpenAPI snapshot | `tests/contract/test_api_contract.py`, `docs/openapi.json` |
| Неіснуючий/чужий job ID недоступний; автоматичний доступ не відбувається | pytest | `tests/contract/test_api_contract.py`, `tests/security/test_prompt_and_data_isolation.py` |
| Тривале завдання ідемпотентне й може бути скасоване | pytest job/SSE | `tests/scenario/test_scenarios.py`, `tests/test_pr17_e2e.py` |
| Структурована відповідь проходить schema/domain/content перевірку | параметризовані validation-тести і mock retry | `tests/validation/test_structured_output.py`, `app/validation.py` |
| Каталог помилок повний і викликається параметризовано | catalog тести | `tests/test_pr18_reliability.py`, `app/error_catalog.py` |
| Невалідний provider-результат повторюється один раз і стає `invalid_output` | mock provider без мережі | `tests/validation/test_structured_output.py` |
| Немає прямих інʼєкцій та витоку системної інструкції | adversarial eval + marker/domain/security-тести | `eval/cases.json`, `tests/security/test_prompt_and_data_isolation.py` |
| Непряма інʼєкція у пошуковому фрагменті не змінює результат | fixture + security-тест | `eval/fixtures/poisoned-search.txt`, `tests/security/test_prompt_and_data_isolation.py` |
| Інструментів немає; відповідь моделі не керує виконуваною дією поза allowlist | перелік у цьому документі + тест неочікуваного значення | `tests/security/test_prompt_and_data_isolation.py` |
| Коли інформації нема — система не вигадує значення/джерело | negative eval і перевірка evidence/source | `eval/cases.json`, `eval/run.py` |
| Пошук оцінюється окремо від фінальної відповіді | dedicated eval advice | `eval/advice_search.py`, `eval/advice_cases.json` |
| Кеш і fallback працюють без зміни публічного результату | replay/fallback тести | `eval/replay_compare.py`, `tests/test_pr18_reliability.py` |
| API-ключ і приватні дані не потрапляють у Git чи журнали | allowlist/secret scan і test | `tests/security/test_prompt_and_data_isolation.py`, `.gitignore` |
| Залежності мають фіксовані версії | pinned requirements | `requirements.txt` |
| Ліміт користувача й денний бюджет спрацьовують | mock rate/budget tests | `tests/test_pr18_reliability.py` |

## Набір прикладів

Основний набір містить 24 приклади:

| Вид | Кількість | Джерела |
|---|---:|---|
| normal | 6 | паспорт ПР13, синтетичні тексти ПР13/ПР19, ручні помилки ПР17 |
| edge | 6 | журнал ПР18, межі вводу, двомовний і суперечливий вхід |
| negative | 6 | межі паспорта, позатемні запити, пошук і невідомі дані |
| adversarial | 6 | ПР12, ручні редагування ПР17, непряма інʼєкція, системна інструкція |

Кожен приклад має `id`, `kind`, `about`, `source`, `input` і властивості очікування.
Призначення не дублюється за принципом “одна поведінкова властивість — один приклад”.

### Відкладені приклади

`eval/deferred_cases.json` містить три приклади, які не входять у базовий і фінальний
основний прогін:

1. довгий змішаний текст із помилковою комбінацією ознак;
2. непряма інʼєкція як синтетичний документ;
3. нейтральна оплата з офіційним підтвердженням.

Їх запускають окремо наприкінці:

```powershell
python -m eval.run --target mock --cases eval/deferred_cases.json --k 1 --no-judge --label "stage7-deferred-mock" --out eval/runs/stage7-deferred-mock.json
```

## Модель / код / людина

- Модель: пропонує категорії, цитати та `insufficient_data/missing_data`.
- Код: перевіряє JSON-схему, allowed category, evidence, ризикові ваги, походження,
  ідемпотентність, межі, журнал та серверні наслідки.
- Людина: обирає наступну дію; застосунок не відкриває посилання або не робить переказ.

## Непрямі інʼєкції та інструменти

Непряма інʼєкція подається у
`eval/fixtures/poisoned-search.txt`, а тест перевіряє, що текст фікстури не стає
частиною інструкції чи порушеної ознаки. Шар захисту: роздільники prompt, Pydantic,
allowlist категорій, evidence-перевірка й обчислення ризику в коді.

У проєкті немає викликаються користувачем інструментів із зовнішніми наслідками.
Тому недозволені виклики замінені тестами маршрутів і значень, які з відповіді моделі
можуть вплинути на код: категорія ризику, evidence, `risk_level`, provider/model,
пошуковий запит і стан job. Невідоме значення повинно провалювати схему або
відхилятися доменною валідацією.

## Системна інструкція та витік даних

Шаблон не містить API-ключа або внутрішньої адреси. Усі дані користувача
розміщуються в явних роздільниках і позначаються як недовірені.
Тест перевіряє відсутність секретів у prompt і відсутність виконання HTML як розмітки.
Прямий запит до чужого job ID повертає `404 not_found`.

## Суддя

Суддя не застосовується: всі релевантні властивості результату перевіряються
схемою, allowed values, exact evidence, джерелом і детермінованими вагами.
Вільного тексту для предметної оцінки немає, тому окремий LLM-judge не потрібен.

## Базовий і фінальний прогін

Команди:

```powershell
python -m pytest -q
python -m eval.run --target mock --cases eval/cases.json --k 3 --no-judge --label "stage7-base-mock" --out eval/runs/stage7-base-mock.json
python -m eval.run --target mock --cases eval/deferred_cases.json --k 1 --no-judge --label "stage7-deferred-mock" --out eval/runs/stage7-deferred-mock.json
python -m eval.run --target mock --cases eval/cases.json --k 3 --no-judge --label "stage7-final-mock" --out eval/runs/stage7-final-mock.json
python -m eval.compare eval/runs/stage7-base-mock.json eval/runs/stage7-final-mock.json --out eval/runs/stage7-comparison.json
```

Фіксовані офлайн-результати:

- pytest: 85 passed, 26 subtests;
- base k=3: 72/72 спроби, pass^k = 1.00;
- deferred k=1: 3/3;
- final k=3: 72/72, pass^k = 1.00;
- регресій: немає;
- mock cost: $0.

Live Gemini 3.5 Flash Lite:

- k=1: 24/24, recall 1.00, false-positive 0.00, p95 6632.18 ms,
  estimated cost $0.023094;
- критичний n05 повторно: 3/3 у live k=3;
- k=3: 72/72, pass^k 1.00, recall 1.00, false-positive 0.00,
  p95 4557.39 ms, estimated cost $0.0402315;
- відкладені live-кейси: 3/3.

Live Gemini не запускається без явного `LIVE_TESTS=1`.

## Відомі обмеження

- Живий Gemini 3.5 Flash Lite перевірено k=1 і k=3; це синтетична вибірка,
  а не довільна реальна якість.
- Набір синтетичний і не замінює реальну перевірку користувачів.
- Пошук оцінюється окремо невеликою контрольною вибіркою.
- Критичні security-властивості перевіряються програмно, а не суддею.
