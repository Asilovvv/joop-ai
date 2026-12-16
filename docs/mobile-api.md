# Mobile app API

The Joop mobile app (Flutter, `mobile/`) talks to the server through `/api/mobile/...` (`joop/web/mobile.py`). It has
two sides: the business's owner and staff (sign-in, bookings) and customers (a business's card and its AI chat).

**Times.** A booking's start and a stay's dates are the business's local time already (`start_local`, `check_in`). Every
UTC time of the staff side (a message's `created_at`, a chat's `last_message_at`, an order's or request's `created_at`,
a review card's `at`, `ai_paused_until`, a deposit's `deadline`) comes with its `*_local` twin: the same moment on the
business's wall clock, without an offset. The account (`login`, `signup`, `me`) carries `now_local`, the business's clock
now. The app writes every time from the twins and takes «сегодня» from `now_local` (`mobile/lib/core/clock.dart`), so a
phone in another zone — an owner abroad, a phone left on Moscow time — shows the hours the panel shows. From a server
without the twins the app falls back to the phone's zone, as before.

| Method and path | What it does |
| --- | --- |
| `POST /api/mobile/login` | `{"company", "password", "user"?}` → a token and who signed in (`owner`, `staff` or `master`) |
| `GET /api/mobile/me` | the business and the person behind the token |
| `GET /api/mobile/summary` | active bookings today, tomorrow and in 7 days, the next visit, and `period`: the line about the end of the trial or paid month (shown above every tab); `ai`: whether customers get the AI's answers right now, as the panel's first chip says it — `ok`, `off` (the owner's switch), `stopped` (payment: `period` says it), `down` (the model fails for everyone); the app shows `off` and `down` above every tab |
| `GET /api/mobile/bookings?day=YYYY-MM-DD&days=N` | bookings of `N` days (1–31) from `day`, the business's local date |
| `POST /api/mobile/bookings/{id}/cancel` | cancels a booking and frees its time, the same code as the panel's button; the customer is told in the chat they booked in where the channel lets the business write first, and only of a visit still ahead (`told`); `tell_yourself`: nobody could write to them about a visit still ahead, so staff should, and `message` holds the words for that, the business's name first (the app offers them in WhatsApp); `waitlist_offered`: how many on the waiting list were offered the time (they hear first). A visit kept in Altegio is cancelled there: 409 |
| `GET /api/mobile/orders` | open orders, newest first, then the last 30 closed; each with its next steps |
| `POST /api/mobile/orders/{id}/status` | `{"status"}`: the next step, the same code as the panel (stock back on cancel, the customer told) |
| `GET /api/mobile/leads` | new requests, then the last 30 done |
| `POST /api/mobile/leads/{id}/done` | marks a request done, with the person's name |
| `GET /api/mobile/stays` | hotels, car rentals, banquet halls: upcoming stays as on the panel's «Брони» page (`kind`: room, car or hall; each with `room`, `check_in`, `check_out`, `nights`, `guests`, the customer, `conversation_id`, `status`); masters get 403, other niches 404 |
| `GET /api/mobile/stays/rooms?check_in=&check_out=` | for «Забронировать»: each room type (car, hall) with `free` — how many are free for all those nights (a hall: the one date); the sign-up example's rooms left out. `why` says why there is nothing to book on any dates, so the app can say more than «none free for these dates»: `example` (the only rooms are the sign-up example), `nobody` (there are none); empty when rooms exist, free or taken |
| `POST /api/mobile/stays` | a guest who phoned or walked in: `room_id`, `check_in`, `check_out` (not for halls), `guests`, `name`, `phone`; the AI's rules (within a year, up to 30 nights, capacity, a free room each night, atomically); `source` staff, so not counted as the AI's work; 409 with the reason |
| `POST /api/mobile/stays/{id}/cancel` | cancels a stay: the room, car or hall is free again for those dates; the customer is told in the chat they booked in where the channel lets the business write first, and only of a stay not yet begun (`told`), as in the panel; `tell_yourself`: nobody could write to them about a stay not begun, so staff should, with the words in `message`. Atomic: a second cancel changes nothing and tells nobody |
| `GET /api/mobile/customers?q=&tag=` | the panel's Клиенты (`customers.listing`): up to 100 customers, newest contact first, `total`, and `tags` (every tag in use, to filter by); `q` is a name or phone (the local «0555 …» form too); a master gets those who came to her. Each row has `visits` with `last_visit_local` and `order_count` with `last_order` (UTC) and `last_order_local`; `counts` says which the sphere shows, as the panel's list does: `visits` (bookings, stays), `orders` (a shop, a water delivery) or `""` (requests only) |
| `GET /api/mobile/customers/{key}` | the customer card (`customers.cards`, the panel's Клиенты): visits, `spend_som`, `rating`, `note`, `tags`, `upcoming`, the last 20 bookings and 10 orders; a master sees only her visits (`customers.for_staff`), 404 when the customer never came to her |
| `POST /api/mobile/customers/{key}` | `{note, tags}` → the card's note and tags (comma-separated, de-duplicated), the panel's code |
| `POST /api/mobile/bookings/{id}/move` | `{slot_id}` → the booking moves to another free time (`joop/reschedule.py`): the new time taken with `claim_slot`, the old one freed and offered to the waiting list, reminder and «да» reset, the customer told in their chat where the channel allows; returns `{booking, told, message}` (`message`: when nobody could be told, the words for staff to send, the business's name first); 409 for a taken time or a booking that does not move (cancelled, in Altegio, paid, more than two hours past its start, or awaiting a prepayment whose deadline is after the new time); a master moves only within her own times |
| `POST /api/mobile/bookings/{id}/deposit` | the panel's «Предоплата получена» (`deposits.mark_paid`): the customer is told in their chat where the channel allows; returns `{booking, told}`; 409 when the booking no longer waits for a prepayment; a master marks only her own |
| `POST /api/mobile/bookings/{id}/pay` | `{amount, method, receipt?}` → what the customer paid after the visit (`cash`/`card`/`transfer`), the panel's Касса code (`cash.record`); amount 0 removes it; 409 for a cancelled booking, 422 for a wrong method or amount |
| `GET /api/mobile/cash?day=` | the day's takings `total`, `by_method`, `visits`, `unpaid` (visits that passed without a payment), `month` {`total`, `paid_visits`}; a master sees her own |
| `POST /api/mobile/services/{id}/available` | `{available}` → the stop list (the panel's «В продаже»): the AI stops offering the item and orders refuse it; masters 403; 409 when the item is sold out by the stock (back via «Склад») or the price list comes from Altegio |
| `GET /api/mobile/schedule?day=` | the day's times that have not started, by person (`from_altegio`): `state` free / closed / busy / booked, `seats`, `taken`, `customer`; `why` as in `slots` when nobody has a time of any kind ahead; masters 403 |
| `POST /api/mobile/schedule/slots/{id}` | `{open}` → close one time, or open a closed or busy one; returns `{changed, offered, bookings}` (`bookings`: left in closed times, to move or cancel; `offered`: waiting-list customers told); 409 for a started time or an Altegio schedule |
| `POST /api/mobile/schedule/day` | `{staff_id, day, open}` → close a person's whole day (ill, on leave) or open its closed times again; same answer |
| `GET /api/mobile/slots?day=` | free times of the day that staff can book a customer into (a master: only hers; the sign-up example's people left out). `why` says why no day has one, so the app can say more than «no free time on this day»: `example` (the only people are the sign-up example), `nobody` (no people), `no_times` (theirs have no free time ahead); empty when the day is simply full or off |
| `POST /api/mobile/bookings` | `{slot_id, name, phone?, service?}` → a booking made by staff (`source: "staff"`, `channel: ""`): takes the slot with `claim_slot` as the AI does, goes to Altegio when the salon uses it (then a phone is required); 409 when the time is taken, 422 for no name or a phone that is not a number. The AI's figures do not count it |
| `GET /api/mobile/ai-results` | what the AI did in the last 14 days (`stats.activity`, the panel's Сводка): `conversations`, `off_hours_conversations`, and only what the niche has — `bookings`/`off_hours_bookings`, `orders`, `stays`, `requests`, `qualified` — plus `handed_to_people`; the AI's own work only (staff bookings and test chats are not counted); masters 403 |
| `GET /api/mobile/review` | «Разбор недели» (`joop/weekly_review.py`, the panel's «Вопросы»): up to 5 dialogues of the last 7 days where the AI answered and the customer left with nothing; each with `id` (the conversation), `at`, `channel`, `customer`, `question`, `kyrgyz` and the last `lines` (`role`: customer or ai); masters 403 |
| `POST /api/mobile/review/{id}` | `{action: "teach", question, question_ky?, answer}` → how the AI should have answered becomes a frequent question; `{action: "ok"}` → the answer was fine; either way the dialogue leaves the list. Returns `{items, saved}`; 422 without a question and an answer, 404 for another business's dialogue |
| `GET /api/mobile/conversations?q=` | the latest 100 real chats (the panel's Диалоги, test chats left out), newest first, with the last message, `ai_paused`, `blocked`; `q` finds by name (any case, Cyrillic too) or phone digits («0555 123» matches +996 555 123…) among the latest 1000; masters 403 |
| `GET /api/mobile/conversations/{id}` | a request's dialogue (last 50 messages), `ai_paused`, `ai_paused_until` (UTC), `takeover_minutes` (the pause the owner chose), `quick_replies` (the panel's ready answers, `{id, title, text}` with the customer's name, address and company filled in), `reply_blocked`; masters get 403 |
| `POST /api/mobile/conversations/{id}/ai` | `{on, hours?}` → staff take the chat over (the AI quiet for `hours`, 1 h – 30 days, 24 by default) or give it back; the panel's «Выключить ИИ» / «Включить ИИ»; returns the dialogue |
| `POST /api/mobile/conversations/{id}/reply` | `{text}` → staff reply through the customer's channel, same code as the panel: pauses the AI, closes the open requests; 422 with the reason when the channel no longer allows it (WhatsApp/Instagram 24 h) |
| `GET /api/mobile/services` | the price list; `altegio`: it comes from the salon's Altegio (rows are not added or edited here), also before the first sync, when there are no rows yet |
| `GET /api/mobile/jobs?q=` | repair, car service, optics, furniture: the panel's «Заказы в работе» — `open` (accepted, in work, ready) and the last 50 issued or cancelled of 120 days, the niche's field `words`, `statuses`, a free `next_number`; `q` finds by receipt number, phone, item or name; masters 403, other niches 404 |
| `POST /api/mobile/jobs` | a receipt taken at the counter: `item` and `customer_phone` required (400), `number` (empty: a free one; 409 when used), `customer_name`, `price`, `ready_by` (YYYY-MM-DD), `note`; returns the list and `job` |
| `POST /api/mobile/jobs/{id}` | `{status, note, price, ready_by}`; becoming «готов» sends the customer the panel's message once, after the change is stored: `customer_told` true / false (staff call) / null (nothing to send) |
| `POST /api/mobile/jobs/example/delete` | the sign-up example's receipts out; `removed` |

### Sign-up and «Запуск» from the phone

| Method and path | What it does |
| --- | --- |
| `GET /api/mobile/niches` | what a business can be, as the site's /signup lists it, and the trial days; 404 while sign-up is closed |
| `POST /api/mobile/signup` | `{name, niche, phone, password, contact_name}` → the business with its trial (`joop/signup.py`) and a token; a few per address an hour (429) |
| `GET /api/mobile/setup` | the panel's launch list (`saas.checklist`, in Kyrgyz for `Accept-Language: ky`): `steps` with `done` (and `altegio` on a step whose prices load from Altegio in the panel), plus the Telegram bot, booking by link and the public page (`online`: label, on, url, QR rows) |
| `POST /api/mobile/setup/telegram` | `{token}` → the bot connected once Telegram accepts the token (`joop/telegram_setup.py`); owner only |
| `POST /api/mobile/setup/page-booking` | `{on}` → booking by link (turning it on opens the public page too); owner only |
| `POST /api/mobile/setup/online` | `{on}` → the public page (price list, catalogue, QR menu); off also stops booking by link; owner only |
| `GET /api/mobile/contacts` | address, phone, hours for customers, working hours, days off, `example` (fields still the sign-up example's); `orders`: the minimum order, delivery fee and free delivery from (som) for a niche that takes orders, with `example`, else null |
| `POST /api/mobile/contacts` | the same fields; a field not sent keeps its value; 422 when the day ends before it starts or a sum is over 10 000 000; order terms are stored only where orders are taken (below 0 → 0, «не применять»); owner only |
| `GET`/`POST /api/mobile/try`, `POST /api/mobile/try/reset` | the test chat (`joop/try_chat.py`): the owner writes as a customer; counted nowhere; reset cancels what the test left — bookings, stays, orders, requests — and returns `cancelled` (how many) and `what` («1 заказ и 1 заявка»; with `Accept-Language: ky` «1 буйрутма жана 1 өтүнмө») |
| `POST /api/mobile/services`, `/services/{id}`, `/services/{id}/delete`, `/services/example/delete` | add, change (name, price, Kyrgyz name, note) or delete a price row, or the sign-up example's rows at once; masters and Altegio price lists refused |
| `GET`/`POST /api/mobile/staff`, `/staff/{id}`, `/staff/{id}/delete`, `/staff/example/delete` | the business's people (tables, groups), or a hotel's room types, a rental's car models, a banquet's halls (`stay_kind`; `units`: how many such rooms or cars, `group_size` from 1; a hall is one), with the free plan's one-master limit; `example` rows marked |
| `GET /api/mobile/accounts` | the panel's «Доступ сотрудников» (owner only): `company` (the company login staff type), `min_password`, `masters` (a login can be a master's), `people` (the business's own people, not the example's), `users` with `active`, `staff_name`, `last_login_local` (business time; set by the panel's and the app's sign-in) |
| `POST /api/mobile/accounts` | `{name, login, password, staff_id?}` → a staff login with the panel's rules (`accounts.add_login`: name, 3–32 Latin letters or digits, unique, password from 8, up to 20 logins); 422 with the reason; `added` |
| `POST /api/mobile/accounts/{id}/active`, `/accounts/{id}/password` | `{active}` turns a login off or on; `{password}` sets a new one (from 8): either ends the login's open sessions |
| `POST /api/mobile/staff/{id}/windows` | `{days, step, start, end}` → free times for 7–30 days from tomorrow in the working hours, days off skipped, nothing twice; not for the example |

Every call after sign-in sends `Authorization: Bearer <token>`.

- **Credentials** are the panel's: the company login (or the phone from sign-up) and its password, or a staff
  member's own login. Failed attempts share the panel's limit: 5 per address, then 15 minutes.
- **The token** is signed with `SESSION_SECRET` and is not stored. It lives 30 days and carries the last characters of
  the password hashes it was issued under: the company's, and a staff login's own beside it. So a new company password
  ends every token of the business at once, the staff's too, as it ends every panel session; a staff login's new
  password, or switching the login off, ends that login's.
- **Rights** follow the panel: a master's login sees and cancels only her own bookings and has no orders or requests
  (403). Settings, channels and payment stay in the panel.
- **Language**: the app sends `Accept-Language: ky` or `ru`, its own language. The server writes in it what it words
  itself: the launch steps of `GET /api/mobile/setup` (joop/checklist_ky.py; the panel's are Russian) and every
  refusal's `error` (joop/errors_ky.py; a sentence it does not know stays Russian), the summary's `period` line
  (joop/period_ky.py) and the people screen's word (`people_label`, `label`). The app asks `/api/mobile/me` again when
  its language changes, so the menu's people word follows it.
- **Sections**: `login` and `me` return `sections` (`bookings`, `orders`, `leads`, `cash`, `stays`, `jobs`) and `stay_kind` from
  the niche, so the app shows the tabs the panel's menu would: a cafe gets orders, a shop has no bookings, a hotel has
  «Брони», a repair shop «В работе».
- Test chats (the panel's and the owner's own test chats in real channels) are left out of bookings, orders, requests and stays.

## Customers

A customer opens one business by its code, the slug in its `/c/<slug>` chat link or QR code, and the app remembers it.
There is no list of all businesses: a business joined Joop for its AI administrator, not for a public directory.

| Method and path | What it does |
| --- | --- |
| `GET /api/mobile/places/{slug}` | the public card: name, address, phone, hours, whether it books, `books_places` (a table or a room is reserved: the button says so, as the counter card does), the price list (with Kyrgyz names), `book_url` (the booking page while customers can book there themselves) and `page_url` with `page_label` (the public page while it is open); with `Accept-Language: ky` both links open the pages in Kyrgyz and `page_label` is Kyrgyz |
| `POST /c/{slug}/chat` | the web chat's own API: the same AI as in WhatsApp; `{"text", "visitor"}` → `{"reply"}` |
| `GET /c/{slug}/updates?visitor=…&after=…` | replies staff wrote from the panel to this customer |

The card shows only what the chat and price pages already show customers: the sign-up example's placeholder prices and
hours are left out, and a business whose chat is switched off is not found. The app keeps one random `visitor` token,
so a customer is the same web-chat visitor for every business; the web chat's limits per visitor, address and
business apply.

Tests: `tests/test_mobile.py`.

- **Deposit**: every booking carries `deposit` — `{due, status, deadline}` (status `awaiting` / `check` / `paid` / `overdue` / `expired`, deadline UTC) or null; `/api/mobile/summary` adds `deposits`, the upcoming bookings whose receipt waits for a look (`check`) or whose deadline passed (`overdue`).
- **Movable**: every booking carries `movable` — false for a visit that has happened or is kept in Altegio; the app offers «Перенести» only when it is true.
- **Customer key**: every booking carries `customer_key`, the card it belongs to (the phone's last nine digits, else the chat), empty when none.
- **Payments**: every booking in `/api/mobile/bookings` carries `suggested_som`, the price-list amount for an unpaid visit (exact service name, plus an accepted add-on), as the panel pre-fills it; 0 when unknown or already paid.
