# Joop AI

[![tests](https://github.com/Asilovvv/joop-ai/actions/workflows/tests.yml/badge.svg)](https://github.com/Asilovvv/joop-ai/actions/workflows/tests.yml)

*Joop (жооп) means "answer" in Kyrgyz.*

Diploma project (category: Full-Stack Project) of Bektur Asilov, COMSE-23, Ala-Too International
University, 2026; supervisor Erustan Erkebulanov. Individual work: the repository's history, pull
requests and CI runs document its progress.

| At a glance (17 December 2026) | |
| --- | --- |
| Stack | Python 3.11/3.12, FastAPI, Jinja2, SQLModel + Alembic, SQLite or PostgreSQL, Claude API (`claude-haiku-5-5`) or any OpenAI-compatible model API, Docker + Caddy; the owner's app in Flutter (`mobile/`) |
| Channels | Telegram (a bot, or the owner's personal account through Telegram Business), WhatsApp Cloud API, Instagram Direct, web chat, a booking page with a QR sign; Altegio for salons that book there; amoCRM / Kommo for deals. All are built and tested against fake APIs; none has served a real customer yet, and [docs/channels.md](docs/channels.md) says what each needs before it can (Instagram: Meta's App Review, 2–5 weeks) |
| Size | about 30,000 lines of Python in `joop/` (without migrations), 81 templates, 78 database migrations, 44 niche packs and 6 generic ones; about 12,800 lines of Dart in the app |
| Tests | more than 1,900 automated server tests (about 35,000 lines) and more than 150 tests of the app, run by GitHub Actions ([tests.yml](.github/workflows/tests.yml), [mobile.yml](.github/workflows/mobile.yml)) for every pull request |
| Evaluation | 730 scripted dialogues, 241 of them in Kyrgyz, for the real model ([eval.yml](.github/workflows/eval.yml)). The last full run, 19 December 2026 on `claude-haiku-5-5` (run 66: all 46 sets, $0.54 in total): 696 of 730 passed (95.3%). The reply was in Kyrgyz in 240 of the 241 Kyrgyz dialogues, the hand-off to staff was right in all 134 dialogues that check it, and the weakest part was actions, 168 of 193: most often the AI asked one more question, such as the exact time, before it saved a booking or an order. The 277 dialogues of the 31 October run (run 33) passed as they did then, 276 of them; 32 of the 34 failures are in the 25 packs added since, whose dialogues the real model answered for the first time (`python -m eval.coverage`, counted against the result files in the `eval-results` branch) |
| History | more than 480 merged pull requests since 29 October 2026 (Bishkek time); every change goes through a pull request, CI has run the tests on each one from the fifth on, and a separate AI agent reviews every five |

| Public site with the live demo | Owner's panel: when customers write |
| --- | --- |
| ![Public site](docs/screenshots/site.png) | ![Owner's panel](docs/screenshots/panel-dashboard.png) |
| **Questions the AI handed to staff become FAQ entries** | **Founder console: businesses, funnel, demo questions** |
| ![FAQ page](docs/screenshots/panel-faq.png) | ![Founder console](docs/screenshots/owner-console.png) |

Screenshots: a local server with demo data. Documentation: [architecture](docs/architecture.md),
[niche packs](docs/multi-niche-design.md), [channels](docs/channels.md), [first launch on a
server](docs/deploy.md), [pilot economics](docs/pilot-economics.md),
[Altegio Marketplace package](docs/altegio-marketplace.md).

An AI administrator for small businesses in Kyrgyzstan. It answers customers in Telegram,
WhatsApp and Instagram Direct, in Russian or Kyrgyz, quotes prices from the business's own price
list, books customers into real free time slots, reminds them the day before, and hands anything
it cannot handle to staff in Telegram. After a booking the customer reads the day, time and person
from the booking itself, not from the model's wording; likewise an order's composition and total and a
room's or hall's dates. A claim sentence naming another time, date or sum is removed, the rest of the reply
stays (`joop/confirmations.py`).

One core serves many niches through **niche packs** (`joop/niches/<name>/`): dental clinics, beauty
salons, cafes and restaurants (table booking, orders with code-computed totals, stop list), real
estate (qualified leads, viewings), car services, training centres, wholesale (orders, leads),
Instagram and Telegram shops (every size an item with its own stock),
renovation and builders (prices «от» per m², a free measurement visit, leads with area and budget),
custom furniture and kitchens (a measurement visit, orders in work that are delivered, not picked up),
car washes and detailing (prices by body type, a box in 15 minutes for «можно сейчас?»),
tyre services (prices by wheel radius, seasonal storage by request, no tyre sales invented),
sewing workshops and tailoring (a fitting is a booking, a batch is a request, a receipt answers «готово ли»),
market stalls (a size series and a retail pair are separate items with their own stock, orders sent by cargo),
neighbourhood groceries (a list priced by code with the delivery fee and its free threshold, goods by weight in steps, «как обычно»),
event agencies and toi organisers (a host on a date is a request, a whole celebration a request with what the manager needs),
lawyers, notaries and accountants (a consultation with its topic, monthly accounting as a request, no advice, tax rates or state fees, no ID numbers asked),
yurt camps (nights in yurts with their own words everywhere, group arrivals as a request, the season kept),
taxi and transfers (a trip as a request, transfer and intercity prices by the route the code finds, the airport included),
print, souvenirs and gifts to order (a mug or a T-shirt with a photo as an order with what to print, a run with a logo as a request the manager prices),
auto parts (compatibility from the catalog, special orders as leads, uncollected reserves in the digest),
car rental (cars booked by days like hotel rooms, deposit and documents from the FAQ),
private kindergartens (places by group, a tour for parents, a waitlist lead),
cakes to order (sold by weight, the date and the inscription in the order),
medical laboratories (prices and preparation, home visits, never reading results),
exam preparation and tutors for ОРТ, ЕНТ and IELTS (trial lessons and mock tests, no promised scores),
cleaning companies (the code multiplies the price per m² by the area and keeps the minimal order; a crew is booked with the address),
drinking water delivery (bottle deposit from the catalog, «как обычно» repeats the last order with the code checking it again; an optional «пора повторить заказ?» reminder at each customer's own pace),
cargo and moving (the code finds the route in the price list in Russian, Kyrgyz or Latin spelling; a missing route gets no invented price),
pharmacies (no dosing or medical advice; a medicine marked «по рецепту» is reserved for pickup only, never delivered, decided by code; a reservation not collected by the end of the next day goes back on the shelf by itself),
optics (eye exams on the optometrist's free windows, glasses in work with «готово?» answered from the order),
fitness clubs, massage and spa, medical centres and labs, veterinary clinics and grooming, driving
schools, hotels and guest houses, banquet and toi halls (one date per hall, held until prepayment),
tours, photo studios, quest rooms / karaoke / bowling, and dry cleaning / repair / tailoring.
A pack sets the panel labels, what a conversation can produce (booking, request, order, lead,
stay, handoff; `stay_by: day` books single dates instead of nights), niche rules, optional modules (`features: [level_test]`, `[area_price]`, `[repeat_order]`, `[route_price]`, `[prescription]`, `[deals]`), demo data and evaluation dialogues. Design: [docs/multi-niche-design.md](docs/multi-niche-design.md).

First market: private dental clinics in Bishkek, where messages that arrive in the evening and at
weekends often go unanswered until the next working day.

## What a business gets

- Replies within seconds at any hour, including nights and weekends.
- Bookings only into free slots, checked by code. Two customers can never get the same slot.
- A Telegram message to staff for every new booking and every request the AI escalates.
- Reminders the day before the appointment and a morning summary for staff.
- A web panel: price list, specialists, FAQ, time slots, bookings, conversations and pilot numbers.
- Staff can take over any conversation, and the AI steps aside.
- Kyrgyz and Russian: the reply follows the customer's language; a language guard rewrites a
  Russian reply to a Kyrgyz message (kept only if every time, date, sum and phone stays the same), and services can
  carry Kyrgyz names.
- Businesses without a schedule in the panel still get bookings: the AI takes a request (name,
  phone, service, preferred time) and staff call back to confirm.
- Cost tracking: tokens and USD per AI reply, shown in the panel.
- If the AI is down for a while (for example, the API balance ran out), customers get a polite
  fallback and staff get a request; when the AI is back, customers nobody answered yet get a real
  answer with an apology for the delay, and staff get one summary.

## Quick start on your computer (about 10 minutes)

You need Python 3.11 or newer and a Claude API key from https://platform.claude.com.

```bash
git clone <this repository> joop-ai && cd joop-ai
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                 # then put ANTHROPIC_API_KEY and SESSION_SECRET into .env
python -m joop create-business --slug demo --name "Demo Dental" --demo   # --niche restaurant | realty | ...
python -m joop chat --slug demo      # talk to the AI in the terminal as a patient
```

`--demo` adds a sample price list, three specialists and a week of free slots. Replace them with
real data in the panel.

A client's price list, FAQ and rules can also come from a YAML profile (format:
[business.dental.example.yaml](business.dental.example.yaml)):

```bash
python -m joop create-business --slug aktish --profile clients/aktish.yaml
python -m joop import-profile --slug aktish --file clients/aktish.yaml   # update later
```

### A demo on a laptop, without a server

```bash
bash demo.command      # macOS: double-click demo.command in Finder
```

The first run (about 3 minutes, needs the internet) installs the dependencies into `.venv`, writes `.env` with a
session secret, asks for a demo password (12 characters or more) and the model key — Anthropic (`sk-ant-…`) or Google
Gemini (`AIza…`, its free tier needs no card; another model than the one the evaluation measured) — checks the key
with one short question, and creates the clinic «Демо Стоматология» (login `demo`) as an owner would leave it before a demo: the
example confirmed as its own data and the booking page open (`create-business --showcase`). Every run then serves the
site, the panel, the founder console (`/owner`, the same password) and Telegram polling on the laptop's Wi-Fi address
(`dev --host 0.0.0.0`) and prints the links: a phone in the same network books from the QR code on «Табличка на
стойку», and the mobile app signs in through «Другой сервер». The clinic's bot connects in «Каналы» without an https
address: this process polls Telegram for it (`Runtime.polled`). Without a key everything but the AI's answers works.
Not for real customers: plain http, an address that changes with the network, no backups (a server:
[docs/deploy.md](docs/deploy.md)).

### Telegram bot without a server

1. In Telegram, open @BotFather, send `/newbot`, copy the token.
2. Run `python -m joop dev --slug demo` and open http://127.0.0.1:8000/login (login `demo`).
3. Open "Каналы", paste the token, save. Message your bot from your phone: it answers.
4. Open "Настройки" and send the shown `/admin <code>` to the bot: booking notifications will
   arrive in that chat. Add the bot to a staff group and send the code there to notify everyone.

`dev` mode polls Telegram, so it needs no public address. For WhatsApp and Instagram you need a
server with HTTPS.

Customers who write to the owner's personal Telegram can be answered too (Telegram Business,
needs Telegram Premium): turn on Business Mode for the bot in @BotFather, then add the bot under
Settings → Telegram Business → Chatbots. Replies go out as the owner; when the owner types in a
chat, the AI pauses there as after any staff reply. Telegram lets the bot write only in chats
active in the last 24 hours, so business-started messages go there only within that window and
broadcasts never do. Only the connection made by an account already linked with `/admin <code>` is
answered (`joop/tgbusiness.py`): anyone with Premium can add a public bot to their own account.
Chats are stored as `bc:<connection>:<chat id>` (`joop/channels/telegram.py`).

## Deploy to a server

You need a small Linux server (2 GB RAM is enough for several businesses), a domain name pointing
to it, and Docker.

No server yet? `render.yaml` deploys a demo to [Render](https://render.com) in about 10 minutes and redeploys
every commit that passed CI; the free instance does not keep its data, so it starts with example companies of
several spheres (`DEMO_COMPANIES`). Steps and limits:
[docs/deploy.md](docs/deploy.md#11-render-a-demo-with-cicd-no-server).

| Server | Price / month | RAM | Pays from Kyrgyzstan |
|---|---|---|---|
| [MyHost.kg](https://www.myhost.kg/en/) VDS-KVM-2G | 1,600 som | 2 GB | Yes: Elkart, MBank, O!Dengi, QR ([payment page](https://www.myhost.kg/oplata.html)) |
| [DigitalOcean](https://www.digitalocean.com/pricing/droplets) Basic | $12 | 2 GB | Card or PayPal |
| [Hetzner Cloud](https://www.hetzner.com/cloud/) CX23 | €5.99 incl. IPv4, excl. VAT | 4 GB | Card or PayPal; often out of stock |

Prices checked on the providers' pages on 29 October 2026.

**One command** on a fresh Ubuntu or Debian server, after the domain's `A` record points to it:

```bash
curl -fsSL https://raw.githubusercontent.com/Asilovvv/joop-ai/main/deploy/setup.sh -o setup.sh && sudo bash setup.sh
```

It asks for the domain and the Anthropic API key (optionally a Telegram bot for your outage alerts), installs
Docker, writes `.env` with fresh secrets and a founder console password, checks DNS, the key and the balance,
starts, and waits for HTTPS. Run it again later to update. By hand instead:

```bash
git clone <this repository> joop-ai && cd joop-ai
cp .env.example .env
# fill in: ANTHROPIC_API_KEY, SESSION_SECRET, DOMAIN=joop.example.kg,
# PUBLIC_BASE_URL=https://joop.example.kg, SECURE_COOKIES=true,
# META_VERIFY_TOKEN and META_APP_SECRET if you connect WhatsApp or Instagram
docker compose up -d --build
docker compose run --rm app python -m joop create-business --slug aktish --name "Ак-Тиш Дент" --password 'panel-password'
```

Caddy obtains the HTTPS certificate automatically. The panel is at `https://<DOMAIN>/login`. In
"Каналы", the "Подключить Telegram" button registers the bot's webhook.

Before going live, `docker compose run --rm app python -m joop check --live` lists what is missing.
Step by step, with backups and updates: [docs/deploy.md](docs/deploy.md).

Backups: the server makes one consistent copy of the database a day into `/data/backups` (SQLite's backup
API; copying the live file in WAL mode can give a broken copy). `python -m joop backup` makes one now.

## Connecting WhatsApp and Instagram

Telegram works the same day. WhatsApp works the same day on a new number the business owns.
Keeping the clinic's existing WhatsApp Business app number, and answering real patients on
Instagram, both require Meta Business Verification and App Review (plan 2–5 weeks). Instagram
reminders are possible only within 24 hours of the patient's last message.

Step-by-step setup, the webhook address and the WhatsApp reminder template:
[docs/channels.md](docs/channels.md).

## Costs

See [docs/pilot-economics.md](docs/pilot-economics.md). In short: the AI itself costs well under
100 som per clinic per month at current Claude Haiku 5.5 prices. The main costs are the server and
WhatsApp message fees for reminders.

## Self-serve sign-up, billing and the founder console

- **Sign-up** at `/signup`: a business picks its niche, gets a sample price list for it and a
  `TRIAL_DAYS` trial. The **launch checklist** (`/panel/setup`) walks it through contacts, price
  list, a **test chat** with its own AI (`/panel/try`), Telegram in one step (paste the BotFather
  token; the webhook is set automatically) and payment. The test chat is a real dialogue, but it
  stays a test: it is left out of every number and report, its bookings never reach Altegio or
  amoCRM, staff get no reminders about them, and «Новый диалог» cancels them and frees the times.
  The sample price list, staff and answers that sign-up adds are fictional: until the owner
  replaces them (or confirms they are real), the dashboard lists them and the checklist does not
  count them as done (`joop/samples.py`).
- **Billing** (`/panel/billing`): `PRICE_SOM` a month by card through FreedomPay Kyrgyzstan, or
  by transfer / QR that the founder confirms. When the trial or the paid month ends (plus 3
  days), the AI stops answering; messages still reach the panel. Businesses created from the
  command line are never blocked. The owner is not left to find out: the morning summary says it
  once at each step — three days left, the last day, the waiting days, the stop — with the link
  to pay, and the free plan when one master works there; after the stop every message from
  Telegram or the site chat (read only by the bot) goes to staff with the reason
  (`joop/period_end.py`). A cancelled subscription gets no reminders to pay. Every panel page
  also carries the state on top while it lasts — about to stop, waiting, stopped, a free plan with
  more than one master, suspended — with «Перейти к оплате» for the owner and «Скажите владельцу»
  for staff; the app gets the same line in `/api/mobile/summary` (`period`).
  A request to pay by transfer reaches the founder's Telegram at once, and while it waits the
  summary and the panel say it is on its way instead of «оплатите». When a payment lands — a card,
  or a transfer the founder confirms or marks — staff get «Оплата … получена, спасибо!» with the
  new end date, once even when FreedomPay repeats its callback.
  At the end of a business's second paid month the console reminds the founder to offer a year
  (`ANNUAL_MONTHS`: a year for that many months' price) with a ready message in the business's
  own numbers (`joop/annual.py`).
- **Stock** (`/panel/stock`): type how many pieces there are and the item is tracked — the AI's order
  checks the count in code («осталось 2 шт.»), takes it, returns it when the order is cancelled, takes the
  item off sale at zero and warns the staff at the minimum; a recount is the inventory, with history.
- **Booking page** (`/m/<slug>` for booking niches): the public price page also shows the masters, the three
  nearest free times and «написать и записаться» buttons for every connected channel where the AI answers;
  the bottom button leads there too, never to a landline. A link for the Instagram bio and the counter card.
- **A master's login**: in «Входы» a staff login can be tied to a master; she then opens only bookings,
  customers and the cash page, each showing only hers (the CSV too), and can change only her own bookings
  and customers; every other section answers 403. Ordinary staff logins and the owner see everything.
- **Cash** (`/panel/cash`): after a visit, one tap records what the customer paid and how (the amount
  is pre-filled from the price list plus the accepted add-on); the page shows the day and the month by
  method, master and service, the morning summary carries yesterday's total (`joop/cash.py`).
- **Funnel** (`/panel/funnel`): requests of the last 30 days by stage — the AI moves them (a staff
  reply → «связались», a booking or order → «записан», the visit time passing → «пришёл»); a person
  only marks «потерян». Two conversions: requests → bookings, bookings → visits (`joop/funnel.py`).
- **Deals** (`/panel/deals`, niches with the pack feature `deals`: realty, wholesale, renovation, furniture,
  events, banquet halls, legal and other long sales): a board of stages the owner names and orders
  (`/panel/deals/settings`, at least one open, one «успешно» and one «отказ» stage). A request becomes a deal with
  one click («В сделку», never from a test chat); cards move by dragging or by the card's own list; a won or lost
  stage closes the deal, back to work opens it; each column's count and sums per currency are counted by code;
  every change keeps a line of history with who and when. The AI never reads deals (`joop/deals.py`).
- **App on the phone**: the panel is a PWA — a manifest and a service worker at `/sw.js`; the
  dashboard offers «Установить» (Android) or the Safari steps (iPhone). Only the shell is cached;
  pages with customers' data always come from the network, offline shows `/offline`.
- **«Где мой заказ?»** (`/panel/orders`): staff move an order Принять → В пути (or Готов к выдаче) →
  Выполнен; at the first two steps the customer gets a message in the chat they ordered from, and the
  AI answers «где мой заказ?» from the same status — only for orders placed in that chat (`joop/order_status.py`).
- **Customers** (`/panel/customers`): a card per phone, assembled by the AI from bookings, orders and
  dialogues — visits, spend by the price list, ratings, last contact; staff add only a note and tags;
  CSV export. Nothing is typed in by hand (`joop/customers.py`).
- **Stories** (`/owner/stories`): Instagram highlight slides about Joop — what it is, how it works,
  features, comparison, services, tips — in one dark style, 1080 × 1920, exported with
  `scripts/export_stories.py`; the case slide is built from a real business's numbers.
- **Founder console** (`/owner`, password `OWNER_PASSWORD`): every business with status, usage,
  AI cost and price; monthly revenue; payments waiting for confirmation; actions: open the
  business's panel, +7 days, mark paid, pause, resume, set an individual price.
- **Позвонить сегодня** (on top of `/owner`, and in the founder's Telegram every morning at 10:00):
  trials and paid months ending in three days (with what the AI did), owners stuck in the setup
  1–10 days after sign-up (with the step they stopped at), AIs stopped for payment in the last two
  weeks — each with the owner's name, phone and what to offer (`joop/founder_calls.py`).
- **Sales pipeline** (`/owner/prospects`): add businesses or paste a CSV list, let the AI draft a
  personal first message in Russian or Kyrgyz, create a demo account for a prospect in one
  click, and move it through new → contacted → replied → demo → trial → paid. Messages are
  sent by the founder himself: no automatic mass messaging or calls.
- **Demo on the prospect's own price list** (`/owner/prospects`, "Сделать демо на их прайсе"): the founder pastes
  a salon's price list from its Instagram post; Joop builds a demo company from it (prices only from the text, a
  week of free times), asks "сколько стоит" and "можно завтра?" through the real engine, and shows the dialogue on
  a phone-sized page to screenshot into the first message, with the message text ready to copy. The demo company
  stays and becomes the prospect's real one when they say yes.
- **Partners** (`/owner/partners`): an SMM specialist or agency gets a link `/r/<code>`;
  businesses that sign up through it are attached to the partner, who earns a set percent of
  every payment they make. The partner sees businesses and money owed on a private page
  `/partner/<secret>`; the founder records payouts.
- **Joop Studio** (`/studio`): a business orders a one-page website, an online menu, a price list or
  slides. In `/owner/studio` the AI drafts the site's text from the order (JSON only, rendered by our
  own template, so the model cannot inject HTML), the founder edits and publishes it at `/site/<name>`
  with a WhatsApp button. In the sales pipeline, "Предложить сайт" drafts a first message offering it.
  "Подключить ИИ-администратора" turns the order into a Joop AI company in one click (services and
  prices from the site, trial period started); once its Telegram bot is connected, the founder pastes
  the bot link into "Ссылка на запись" and the site's main button becomes "Записаться через ИИ"
  (only t.me, wa.me and Instagram links are accepted).
- **Level test** (training centres, `/panel/tests`): the school uploads its own questions (CSV: section;
  question; 2-6 options; right answer) and a level scale ("0-10 A1"). In a chat the AI gives the student a
  personal link `/t/<token>`; code (not the model) grades the answers, the result goes back to that chat,
  the school gets a Telegram note and a lead, and the AI then offers groups of that level. A shared link
  `/test/<code>` works for the website, QR codes and Instagram. The panel shows links, finished tests,
  bookings after the test and the conversion. The AI never guesses a level from the chat.
- **QR menu / price list online** (`/panel/menu`): any company can open a phone page `/m/<slug>` built from
  its catalog (categories, prices, stop list, Russian/Kyrgyz names) with an "order" button to its bot or
  WhatsApp, and print a sheet of QR codes, one per table (`/m/<slug>?t=5` shows "Стол 5" and puts the
  table number into the WhatsApp message). Off until the company turns it on.
- **Ratings and coming back** (`/panel/followups`, off by default): two hours after a visit the AI asks
  for a 1-5 rating; 4-5 get a link to leave a review on 2GIS / Google Maps, 1-3 go to the staff at once
  as a handoff. Each service can have "invite again after N days" (manicure 21, cleaning 180): the AI
  invites the customer back unless they have already booked or were invited from "Пустые окна" in the
  last two weeks. Messages go only where the channel allows
  (Telegram any time, WhatsApp / Instagram within 24 hours); the rest is listed for the staff.
- **Trust at first contact**: in WhatsApp and Instagram the first reply to a new customer opens with one calm
  line, "Я ИИ-помощник «…»: отвечаю сразу, а если нужно — позову администратора" (Kyrgyz when the customer
  writes in Kyrgyz); the model's own greeting is dropped so nobody is greeted twice. Telegram says it in the
  `/start` greeting and the web chat in its header. Added by code, so the prompt is unchanged.
- **Day-7 report**: the morning after the seventh day with real customers, the owner gets the week in numbers
  (customers answered and how many after hours, bookings, orders, value at their own exact prices, handoffs), the
  trial days left and the subscription price with how to cancel. Sent once.
- **Week-one review**: for a business's first seven days with real customers, the morning summary carries up to
  three of yesterday's dialogues (customer line, AI answer, link) and asks the owner to check them.
- **Add-on after a booking** ("Прайс" → "Что предложить к записи"): per service, one other service with an exact
  price. After an AI booking, code (not the model) adds one line: "Хотите добавить «…» — 300 сом?". "Да" within two
  hours adds it to the booking and tells staff to check the time; "нет" closes it; anything else goes to the AI.
  No offer when the same reply asks for prepayment or intake answers. The monthly report counts the add-ons.
- **amoCRM / Kommo** ("Каналы", owner only): with the account address and a long-lived token of a private
  integration, every booking, request and order the AI takes becomes a deal with the customer's contact (name,
  phone), tags "Joop AI" and a note (what they wanted, prepayment, order lines, link to the dialogue), within a
  scheduler tick. A deal the CRM rejects is skipped and shown; a revoked token stops sending until it is replaced.
  The API is reached only on amocrm.ru / amocrm.com / kommo.com addresses; the token is encrypted at rest.
  Tested against a fake amoCRM API.
- **Business OS** ("Каналы", owner only, shown when the server sets `BUSINESS_OS_URL`): the same bookings, requests
  and orders become deals in the company's Business OS, the CRM that runs next to Joop AI. The owner pastes an API
  key made in Business OS; it is checked with Business OS before it is saved and encrypted at rest. Each item is one
  event with a stable id, so a lost answer never makes a second deal; a rejected item is skipped and shown, a revoked
  key stops sending until it is replaced. Only the server's own Business OS address is ever called. Tested against a
  fake Business OS API.
- **Staff logins** ("Доступ сотрудников", owner only): each administrator gets their own login (company login +
  own login + password). Staff work with dialogues, bookings, requests, the price list and the FAQ; settings,
  channels, payment, broadcasts and logins stay with the owner, who logs in with the company password as before.
  The staff member's name is kept next to the replies they send and the requests they close; a login turned off
  ends its sessions at the next click.
- **Reply from the panel**: staff answer a customer on the dialogue page through the customer's channel:
  Telegram through the bot at any time, WhatsApp and Instagram within 24 hours of the customer's last message,
  the web chat by showing the reply on the chat page (while it is open, and on the next visit from the same
  browser). The AI then stays quiet in that chat for 12 hours and the chat's open requests are closed. While
  staff answer a Telegram or web chat customer, every new message from that customer comes to the staff's
  Telegram with a link to the dialogue.
- **Requests nobody answered**: during working hours, a request the AI handed to staff that is still open
  after 30 minutes (settings, 0 = off) goes to the staff's Telegram once, several in one message; a request
  that came at night is due 30 minutes after opening. It counts as answered when marked "Готово" or when
  staff replied in that chat. The morning summary counts requests still open.
- **Booking through the API** ("API и вебхуки", off by default, `joop/api.py`): with the business's API key, a
  site's form or a partner's AI assistant reads free times (`GET /api/v1/slots?date=`) and books one
  (`POST /api/v1/bookings` with `slot_id`, `name`, `phone`, `service`) by the AI's rules: a real free time of
  a real person (no sign-up example, no inactive or Altegio staff) after the niche's lead time, a table big
  enough for `party_size`, claimed atomically, a valid phone, an active subscription. Businesses on Altegio
  are refused. No prepayment is asked (Joop has no chat with that customer). Staff get «Новая запись через
  API», and the webhook announces it.
- **MCP for other AI assistants** (`joop/mcp.py`): `POST /mcp` with the same API key speaks MCP (Streamable
  HTTP, JSON replies). Tools: `business_info` (name, address, hours, price list without the example or the
  stop list), `free_slots` and `book` (only when booking through the API is on, by the same rules).
  The key travels in the `Authorization: Bearer` header, so it suits clients that set headers (Claude
  Desktop through `mcp-remote`, SDK clients, partners' agents); hosted connectors that expect OAuth
  discovery cannot use it yet. No JSON-RPC batches (protocol 2025-06-18 and newer).
- **Missed calls** ("Каналы" → "Пропущенные звонки", `joop/missed_calls.py`): the owner's Android phone
  (MacroDroid: trigger "Call Missed", action "HTTP Request") or a virtual PBX posts each missed call to
  `/webhooks/missed-call/<slug>` with the secret in the `X-Joop-Token` header. Joop writes to the caller in
  WhatsApp (free text within the 24-hour window, else the owner's approved template, `{{1}}` = business name)
  so the AI can take it from there, and tells staff in the alerts chat; without a template or WhatsApp, staff
  just get «Пропущенный звонок: номер. Перезвоните». Repeated rings within 30 minutes count once.
  Each call is kept (`MissedCall`), and the Monday report says what the calls became: written to,
  answered, booked or ordered within a week.
  A leaked code cannot turn the business's WhatsApp into a mailer: at most 20 callers an hour and 100 a
  day are written to, strangers with a foreign country code are not written to first, and a caller who
  has not answered Joop's message is not written to again within a day.
- **Price list and FAQ from text** ("Прайс" and "Вопросы", "Заполнить из текста"): the owner pastes a price
  list from Instagram, a WhatsApp message or a page of the website; the AI proposes services and FAQ entries,
  and code keeps a price only if every number of it is in the pasted text, drops services with no word from
  the text and answers with numbers the text does not have, and marks duplicates. Nothing is saved until the
  owner checks and edits the preview. Up to 10 runs a day per business. A link to the business's own website
  works too (`joop/sitefetch.py`): the page is fetched with every address checked public and the connection
  pinned to it, at most 3 redirects and 2 MB, and only its visible text goes to the AI. Instagram and 2GIS
  pages need a logged-in browser, so for them the owner is asked to copy the text.
- **Prepayment** (settings "Предоплата за запись", off by default): right after the AI books, the customer
  gets the amount, how to pay (a transfer by phone number or the business's own payment link) and a deadline,
  never later than an hour before the visit. Joop does not touch the money. A receipt photo or "оплатила"
  goes to staff as "please check", staff press "Предоплата получена" on the "Записи" page and the customer
  is told. If nothing comes by the deadline, staff are told, or the booking is released and the customer
  is told why, if the business chose that.
- **Broadcasts** (`/panel/broadcasts`): one message to a group of customers: everybody who wrote, those
  who visited, those not seen for N days, those who had a given service, or those who wrote but never
  booked. The owner sees how many will get it per channel, can send a test to their own Telegram and may
  add a Kyrgyz version for customers who write in Kyrgyz. Channel rules hold: Telegram any time, WhatsApp
  and Instagram only within 24 hours of the customer's last message; web-chat visitors cannot be reached.
  Every message ends with "ответьте «стоп»"; "стоп" after a broadcast (or "отписаться" any time) turns
  them off for that customer, with everything else the business sends unasked: rating requests,
  invitations, the follow-up, reorder reminders, back-in-stock notices. "стоп" also counts as the
  customer's next word after any of those; in the middle of a booking it still means "wait". Reminders
  of the customer's own booking stay. At most one broadcast a day, sent in batches from 10:00 to 20:00;
  the owner gets the result in Telegram.
- **Group classes** (packs with `features: [group_classes]`: fitness, training centres): a resource with
  "Мест в группе" = 12 gets slots that take up to 12 bookings; a claim takes one seat per person atomically
  (`claim_slot(slot, count)`), the slot closes when full, cancelling frees the same seats. The AI sees
  "свободно мест 5 из 12" and offers another class when there are not enough seats.
- **Waitlist**: when the AI takes a booking request without a slot (the wanted time was busy), code puts
  the customer on the waitlist with the day they named. When staff cancel a booking or reopen a slot, the
  first three customers waiting for that day are told in their chat; whoever answers first is booked by
  the AI as usual, so a slot is never promised twice. The list is on the "Записи" page.
- **Closing a day** (`joop/schedule.py`; «Закрыть день» on the panel's «Окна» and in the app's «Окна»): a doctor is
  ill. Her times that have not started become `closed`: nothing claims them, and `release_slot` keeps them closed, so
  moving or cancelling her patients does not hand the day back to the AI. The bookings already there are listed to be
  moved or cancelled. Opening offers the times to the waitlist. Altegio schedules are refused (the sync would undo it).
- **The customer cancels or moves their own booking** (`joop/selfservice.py`; «Клиент может сам отменить или перенести
  свою запись через ИИ» in Настройки, on by default): «не смогу завтра, перенесите на четверг». The model sees the
  chat's upcoming bookings with numbers and answers with `change` {booking_id, cancel | move, slot_id}; code checks
  that the booking came from this chat and is more than two hours ahead, does it with `joop/reschedule.py`, and
  writes the reply itself (the model's own wording is not trusted for it). Staff get a note, the freed time goes to
  the waitlist. A booking in Altegio, a prepaid cancellation, a visit within two hours or anything not found goes to
  staff as a request, as before.
- **Moving a booking** (`joop/reschedule.py`; «Перенести» on the "Записи" page and in the mobile app): the customer
  asked for an hour later. The booking keeps its row (its chat, prepayment and upsell) and takes another free time
  the way the AI takes one; the old time is freed and offered to the waitlist, the reminder and the customer's «да»
  are reset, and the customer is told in their chat where the channel allows it. Only a visit that has not happened
  moves: not a paid one (the cash counts it on its day), not one of hours ago, not one kept in Altegio.
- **Passes and packages** (`features: [memberships]`: fitness, spa, beauty, training centres; panel
  "Абонементы"): staff record "10 занятий" with the customer's phone and mark each visit. The AI answers
  "осталось 3 из 10, действует до 30.11" only to a chat it can trust with that phone (the WhatsApp number
  itself, or a chat with a past visit); otherwise it names no numbers and hands over to staff.
- **Order status** (`features: [jobs]`: dry cleaning / repair / tailoring pack `repair`, car services;
  panel "Заказы в работе"): staff record what was left, with a receipt number and phone, and change the
  status. The AI answers "готово?" only for a job tied to the customer — the WhatsApp number itself, or the
  receipt number together with the phone given at drop-off. Marking a job ready messages the customer.
- **Questions before a visit and loyalty** (panel "Отзывы и возврат"): right after booking the AI asks
  the company's questions (up to 5); the customer's next message is saved with the booking and sent to
  staff, and still reaches the AI. "Every N-th visit — reward": code counts earlier visits by phone and the
  confirmation says "Это будет ваш 5-й визит — скидка 20%".
- **Hotel room calendar** (outcome `stay`, hotel pack): room types are resources with "Номеров этого
  типа" and guests per room. The AI fills `stay` (room, dates, guests, contacts); code checks every night,
  stores one `RoomNight` per room per night under a unique key, so the last room cannot be sold twice, and
  offers other free room types when needed. Panel "Брони номеров": two-week occupancy grid and cancel.
- **Weekly report**: every Monday, with the morning summary, the owner gets the week in numbers:
  customers answered, how many outside working hours, bookings, requests and orders.
- **Confirming a visit from the reminder**: the reminder ends with "Ответьте «да», если придёте"; a short
  "да" / "приду" / "ооба" is taken by code and marks the booking confirmed. The morning summary lists today's
  bookings nobody confirmed, so the administrator calls them first; the "Записи" page shows ✓ or "без ответа".
  A "да" counts only while the reminder's question is the AI's last word in the chat — a "да" to a later
  question goes to the AI as usual, and a "да, перевела" is a payment first. Optional (settings
  "Подтверждение записи", off by default): a booking still unconfirmed N hours (at most 12) before the visit is
  released, the customer is told, the waitlist gets the time, staff get a note — only when the text with the
  question was delivered (not a WhatsApp template) at least three hours earlier and no prepayment came.
- **Follow-up to a customer who asked and went quiet** (settings "Клиент спросил и замолчал", off by
  default): two hours after the customer's last message, in working hours, one message with the two nearest
  free times — "Если удобно, могу записать вас: … Напишите «да» или другое удобное время". Once per
  conversation; never to customers who booked, ordered, were handed to a person or opted out. The Monday
  report counts the follow-ups and the bookings made after them.
- **Chat audit** (`/audit`, public): a prospect drops WhatsApp chat exports (.txt, Android / iOS / US formats)
  and sees at once how many customer messages came outside working hours, the usual reply time, how many
  questions stayed unanswered and how many price questions waited over an hour. No model call; files are parsed
  in memory and kept at most 15 minutes for the lead form; customers' names never appear. A phone number
  creates a prospect in the sales pipeline with the numbers and tells the founder in Telegram.
- **A returning customer is recognised**: when the chat's phone is known, the prompt carries one line from the
  database — how many visits, the last service and specialist, what they usually take — so the AI can offer
  "как в прошлый раз" instead of asking everything again; an upcoming booking is named so nobody is booked twice.
  Facts only; the prompt's rules are unchanged.
- **ROI calculator on the landing page** (`/#roi`): the visitor's own numbers — messages a day, share outside
  working hours, conversion, average ticket, an administrator's salary — give the bookings and som lost a month,
  the payback in days at the current price and the ratio to a salary. Arithmetic in the page, nothing sent.
- **Empty slots** (`/panel/gaps`, "Пустые окна"): free times for the week ahead and the regulars to invite into
  them — the service's repeat interval has passed, or a customer with two or more visits has not been seen for
  a month — with no upcoming booking, no opt-out and no invitation since their last visit in the last two weeks,
  from this page or the automatic one (one invitation to come again, then two weeks of quiet, whoever sent it).
  For each, a drafted
  message with the two nearest free times, preferring the specialist they last saw; one click sends it, or all
  at once; WhatsApp and Instagram customers outside the 24-hour window are listed as calls with the phone. The
  Monday report counts invitations and the bookings that followed.
- **The owner's numbers by a command in Telegram**: in the chat linked with `/admin`, `/today` gives the
  morning summary right now (bookings, who did not confirm, free slots), `/week` the last seven days, `/gaps`
  the free times ahead and how many regulars are due, `/help` the list. Counted by code from the database;
  only for chats on the business's admin list; no messages are stored.
- **A card for the counter** (`/panel/card`, "Табличка на стойку"): a printable A5 card with a QR code to the
  chat the owner picks — the Telegram bot, WhatsApp or the web chat — "Запись 24/7 — напишите нам" in Russian
  and Kyrgyz, the business's name and "Отвечает Joop AI". Every visitor who also runs a business sees it.
- **Instagram comments answered in Direct** ("Каналы", off by default): a question left as a comment under a
  post or reel ("Сколько стоит?", a "?" or one of the business's keywords) gets the AI's answer as a private
  reply through the comment — Meta opens the Direct thread that way, one reply per comment within seven days —
  plus a short public pointer under the comment ("Ответили вам в Директ"); anything further is the usual
  dialogue. "Красиво!" is left alone. Needs the `comments` webhook field and `instagram_manage_comments`.
- **Sales playbook** (`/owner/playbook`, founder console): the first-ten moves from the strategy and the
  competitor research — the 60–90-second video teardown script, what to offer and the price anchor (an
  administrator's salary, not a competitor's plan), objections with answers, where to look, the first week.
- **A case with real numbers** (founder console → "Кейс" next to a business): one page for 14/30/90 days —
  customers answered, share outside working hours, bookings the AI made and their worth at the business's own
  price list, ratings, returns, handoffs — in Russian or Kyrgyz, to screenshot for Instagram or send as a link.
  Only numbers from the database; bookings without an exact price are named as not counted.
- **Cancel in one click** (`/panel/billing`): the owner cancels the subscription himself with a one-line
  reason; the AI keeps answering until the paid period ends, nothing is charged after, and "Возобновить"
  undoes it at any time. The founder gets a Telegram note with the reason and the phone.
- **Personal support in the first month**: for 30 days after sign-up the panel's sidebar shows the
  founder's WhatsApp and Telegram (`CONTACT_PHONE`, `CONTACT_TELEGRAM`), so the first question goes to
  a named person, not a form.
- **Free plan for a solo master** (`/panel/billing`, "Перейти на бесплатный тариф"): one active master,
  no expiry, the AI works as usual and signs the first reply of each conversation and every booking
  with "— отвечает Joop AI … · <site>" in WhatsApp, Instagram and Telegram. A second master needs the
  paid plan; a payment moves the business to it and the signature goes away.
- **Retention on the pilot page** (`/owner/pilot`, "Удержание"): of the businesses signed up 30 and 90
  days ago, how many still pay, use the free plan or are in a trial; and how many of each business's
  first-week dialogues a person opened in the panel in that week (`Conversation.reviewed_at`).
- **The founder's one line a week**: every Monday after 09:00 Bishkek the scheduler counts the week
  that ended (paying businesses and their monthly sum, free and trial ones, bookings through the AI,
  dialogues, handoffs, failures, sign-ups, cancellations, day-90 retention), keeps the line on the
  pilot page as the journal and sends it to the founder's Telegram (`FOUNDER_BOT_TOKEN`,
  `FOUNDER_CHAT_ID`). One line per week whatever restarts happen.

## Database migrations

The schema is managed with Alembic (`joop/migrations`). The server applies pending migrations on
start; `python -m joop migrate` does it by hand. After changing a model, generate a migration with
`python -m joop make-migration "what changed"`, review it, and commit it with the model change:
a test fails when models and migrations differ. Back up the database file before upgrading a live
server.

## Configuration

All settings are environment variables; see [.env.example](.env.example).

| Variable | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | Claude API key |
| `JOOP_MODEL` | Model for replies, default `claude-haiku-5-5` |
| `JOOP_THINKING`, `JOOP_EFFORT` | Thinking mode (`disabled` for speed) and effort level |
| `SESSION_SECRET` | Signs panel login cookies; any long random string |
| `PUBLIC_BASE_URL` | `https://` address of the server, for webhooks |
| `META_VERIFY_TOKEN`, `META_APP_SECRET` | Meta webhook verification and signature check |
| `DATABASE_URL` | SQLite by default; Postgres works with a driver such as `psycopg` |
| `SCHEDULER_ENABLED` | Reminders and morning summary |

## Development

```bash
python -m pytest -n auto  # 2081 tests: engine, niches, orders, migrations, channels, panel, webhooks, evaluation
```

The tests use a fake model and fake channels, so they need no keys or network.

Security checks run on every push too (`.github/workflows/security.yml`): known vulnerabilities in the pinned
packages, dangerous code patterns, committed secrets. What protects the data, layer by layer: [docs/security.md](docs/security.md).

## Evaluation with the real model

Scripted conversations check grounding, Kyrgyz replies, booking capture, escalation, medical
safety and prompt-injection resistance:

| Profile | Cases |
|---|---|
| [business.example.yaml](business.example.yaml) (beauty studio) | [eval/cases.yaml](eval/cases.yaml), 24 |
| [business.dental.example.yaml](business.dental.example.yaml) (dental clinic) | [eval/cases_dental.yaml](eval/cases_dental.yaml), 14 |

```bash
python -m eval.run_eval business.dental.example.yaml eval/cases_dental.yaml eval/results_dental.json
```

Every niche pack has its own set (12–13 dialogues, at least 4 in Kyrgyz):

```bash
python -m eval.run_eval restaurant     # or: dental, beauty, realty, auto, education, wholesale, all
```

The run prints pass/fail per case, average and maximum reply time, cost per conversation and how
often the language guard fired, and saves everything to a JSON file. On GitHub, Actions → eval →
Run workflow does the same with the repository secret `ANTHROPIC_API_KEY` and keeps results on the
`eval-results` branch. On macOS, double-click `eval.command`. Have a native speaker review the
Kyrgyz cases and the `name_ky` values before reporting results.

Each case also counts towards the metrics its expectations check: invented facts (`must_not_contain`,
`must_not_match`), correct answer (`must_contain_any`), action accuracy (`expect_lead`, `expect_order`,
`expect_change`), hand-off accuracy (`expect_handoff`) and Kyrgyz reply (`expect_lang: ky`). A case with
`given_booking` starts with the customer's own booking already made from that chat, so `expect_change` measures the
AI cancelling or moving it on request (the dental pack's `selfservice_*` cases). The thesis table, per set and
in total, in Markdown or LaTeX:

```bash
python -m eval.summary --thesis eval/results*.json
python -m eval.summary --thesis --latex eval/results*.json
```

Which of today's dialogues the real model has ever answered, and how stored runs went by language (the numbers the
table at the top and the project's slides quote):

```bash
git fetch origin eval-results && git worktree add ../eval-results origin/eval-results
python -m eval.coverage ../eval-results/runs --runs 30-35
```

Without a key, `python -m eval.run_eval all --dry-run` runs all cases with one scripted reply and no
model (about 20 seconds). It checks that every profile and case loads and runs and writes to
`eval/dryrun/`; its numbers are marked as a dry run and are not results.

Native-speaker review of the Kyrgyz replies (after a real run):

```bash
python -m eval.review_sheet make eval/results*.json --sample 40   # eval/kyrgyz_review.csv, opens in Excel
python -m eval.review_sheet score eval/kyrgyz_review.csv --latex   # after the reviewer has filled it in
```

The sheet lists each Kyrgyz case: the customer's messages, the bot's final reply and the automatic
language check. The reviewer fills in: is the reply in Kyrgyz (да/нет); correctness 1–5 (grammar and
meaning, 5 = no errors); naturalness 1–5 (5 = a real administrator would say it this way); a better
wording; a comment. `score` reports the mean grades, the share of 4–5, and how often the automatic check
agrees with the reviewer, listing the cases where it passed a reply the reviewer says is not Kyrgyz.
How the parts fit together: [docs/architecture.md](docs/architecture.md).

## Demo video

`scripts/record_demo.py` records the demo walk-through as one MP4 with captions (English or Russian): a clinic
signs up, the owner asks the AI in Kyrgyz and Russian in the test chat and books a visit, a customer books from a
phone on the booking page, the owner sees both bookings. It starts a server of its own with an empty database and
drives a real browser. In the test chat every answer is written by the model while the recording runs; after a
booking the code adds the line with the saved time and doctor, as it does for every customer. The chat on the
site's first page is an illustration, not the model.

```bash
pip install playwright && playwright install chromium     # ffmpeg is needed too
python scripts/record_demo.py out/demo --captions en      # needs ANTHROPIC_API_KEY
```

On GitHub: Actions → demo-video → Run workflow (with a second provider: `provider=openai`, `base_url` and `model`, as for
the evaluation); the MP4 files and the dialogue as text are an artifact of the run.
The run fails and keeps no video when, in the test chat, the model does not answer or the code answers in its
place; the Kyrgyz answer does not name the price list's price as a number of its own («1 500» is not «500») or is in
Russian; the answer about free time names a time «Окна» does not show free or leaves out the earliest one; no booking
stands among «Предстоящие» at that earliest time (the waiting list and cancelled rows do not count); or an answer is
not on the screen while its caption is. A run against a stand-in model (the recorder's own test) is marked
«TEST RUN» on every frame and in the file's name.

## Known limitations

- The fixed replies for voice notes and errors are in Kyrgyz and Russian; the Kyrgyz wording needs
  a native speaker's check.
- Voice notes: with `STT_PROVIDER=elevenlabs` they are recognised and answered like text (the dialogue
  shows "[голосовое] …"); otherwise, or if recognition fails, the AI asks the customer to write and sends
  the voice note to staff. Recognition of Kyrgyz has not been measured on real customers' voice notes yet,
  and the ElevenLabs call has been tested only against a fake API.
- Two roles only (owner and staff). Failed logins are limited per address and per
  company, with a 15-minute lockout (the limit lives in memory and resets on restart).
- Channel tokens are encrypted in the database when `TOKEN_ENCRYPTION_KEY` is set
  (`python -m joop gen-key`, then `python -m joop encrypt-tokens` for tokens saved earlier).
  Keep a copy of the key apart from the database backups: a lost key means reconnecting every channel.
- Customers cancel and move their own bookings in the chat (`joop/selfservice.py`), but only bookings made from that
  chat and more than two hours ahead; Altegio bookings and cancelling a prepaid visit still go to staff. The rule's
  wording has not been through a run of the evaluation with the real model yet.
- The service stores patient names, phone numbers and what they wrote. Agree with each business in
  writing how this data is processed and stored, as personal data rules require.
