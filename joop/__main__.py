"""Command line entry point: ``python -m joop <command>``."""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys

from sqlmodel import select

from .config import get_settings
from .db import init_db, new_session
from .models import Business
from .presets import SlugTaken, create_business, showcase
from .niches import all_packs
from .profile import ProfileError, apply_profile, load_profile
from .security import hash_password


def _find(slug: str) -> Business | None:
    with new_session() as s:
        return s.exec(select(Business).where(Business.slug == slug.strip().lower())).first()


def _password(given: str | None) -> str | None:
    """--password, or an interactive prompt. `docker compose run` without -it has no terminal: say so instead of
    crashing with EOFError, which the first server launch did."""
    if given is None:
        if not sys.stdin.isatty():
            print("Нет терминала для ввода пароля. Передайте его параметром: --password 'ваш-пароль' "
                  "(или запустите с docker compose run -it ...).")
            return None
        try:
            given = getpass.getpass("Пароль для входа в панель (от 8 символов): ")
        except EOFError:
            print("Пароль не введён. Передайте его параметром --password.")
            return None
    password = given
    if len(password) < 8:
        print("Пароль должен быть не короче 8 символов.")
        return None
    return password


def cmd_make_migration(args) -> int:
    from .migrate import make_migration

    make_migration(args.message)
    print("Миграция создана в joop/migrations/versions. Проверьте её перед коммитом.")
    return 0


def cmd_gen_key(_args) -> int:
    from .crypto import new_key

    print("Добавьте строку в .env на сервере и сохраните копию ключа отдельно (без него токены не расшифровать):")
    print(f"TOKEN_ENCRYPTION_KEY={new_key()}")
    return 0


def cmd_encrypt_tokens(_args) -> int:
    """Re-save channel tokens so values written before the key was set get encrypted."""
    from sqlalchemy.orm.attributes import flag_modified

    from .crypto import KeyError_, _fernet

    try:
        if _fernet() is None:
            print("Сначала задайте TOKEN_ENCRYPTION_KEY (python -m joop gen-key).")
            return 1
    except KeyError_ as exc:
        print(exc)
        return 1
    init_db()
    n = 0
    with new_session() as s:
        for b in s.exec(select(Business)).all():
            for field in ("telegram_bot_token", "wa_access_token", "ig_access_token", "altegio_token", "crm_token", "bos_key"):
                if getattr(b, field):
                    flag_modified(b, field)
                    n += 1
            s.add(b)
        s.commit()
    print(f"Зашифровано токенов: {n}.")
    return 0


def cmd_init_db(_args) -> int:
    init_db()
    print("База данных готова.")
    return 0


def cmd_create_business(args) -> int:
    init_db()
    password = _password(args.password)
    if password is None:
        return 1
    profile = None
    if args.profile:
        try:
            profile = load_profile(args.profile)
        except (OSError, ProfileError) as exc:
            print(f"Профиль не загружен: {exc}")
            return 1
    with new_session() as s:
        try:
            business = create_business(
                s, slug=args.slug, name=args.name or (profile or {}).get("name", args.slug), password=password,
                niche=args.niche, demo=args.demo and profile is None,
            )
        except SlugTaken:
            print(f"Логин «{args.slug}» уже занят.")
            return 1
        if profile is not None:
            apply_profile(s, business, profile)
        if args.showcase:
            showcase(s, business)
        s.commit()
        print(f"Готово. Логин панели: {business.slug}")
        print(f"Код для уведомлений в Telegram: /admin {business.admin_link_code}")
        if args.showcase:
            print("Для показа: пример считается данными компании, страница записи открыта.")
        elif args.demo:
            print("Добавлены демо-данные ниши и окна на неделю. Замените их в панели на настоящие.")
    return 0


def cmd_import_profile(args) -> int:
    init_db()
    try:
        profile = load_profile(args.file)
    except (OSError, ProfileError) as exc:
        print(f"Профиль не загружен: {exc}")
        return 1
    with new_session() as s:
        business = s.exec(select(Business).where(Business.slug == args.slug.strip().lower())).first()
        if business is None:
            print("Компания не найдена.")
            return 1
        apply_profile(s, business, profile, replace=not args.keep)
        s.commit()
    print("Профиль загружен: прайс, вопросы и правила обновлены. Проверьте их в панели.")
    return 0


def cmd_set_password(args) -> int:
    init_db()
    password = _password(args.password)
    if password is None:
        return 1
    with new_session() as s:
        business = s.exec(select(Business).where(Business.slug == args.slug)).first()
        if business is None:
            print("Компания не найдена.")
            return 1
        business.admin_password_hash = hash_password(password)
        s.add(business)
        s.commit()
    print("Пароль обновлён.")
    return 0


def cmd_check(args) -> int:
    from .config import get_settings
    from .ops import launch_checks, live_model_check, report

    settings = get_settings()  # reads .env like the server does
    text, ready = report(launch_checks(settings, live=(lambda: live_model_check(settings)) if args.live else None))
    print(text)
    return 0 if ready else 1


def cmd_backup(args) -> int:
    from pathlib import Path

    from .config import get_settings
    from .ops import make_backup
    from .timeutil import utcnow

    path = make_backup(get_settings(), utcnow(), Path(args.to) if args.to else None)
    print(f"Резервная копия: {path}" if path else "База не SQLite: сделайте копию средствами вашей базы данных.")
    return 0 if path else 1


def cmd_restore_copy(args) -> int:
    from pathlib import Path

    from .config import load_dotenv
    from .offsite import CopyError, restore

    load_dotenv(os.environ.get("JOOP_ENV_FILE", ".env"))
    try:
        out = restore(Path(args.file), Path(args.out))
    except (CopyError, OSError) as exc:
        print(exc)
        return 1
    print(f"База восстановлена в {out}. Дальше: docs/deploy.md, раздел 7 «Backups».")
    return 0


def cmd_ky_phrases(args) -> int:
    from pathlib import Path

    from .ky_phrases import collect, to_csv

    phrases = collect()
    if args.csv:
        Path(args.csv).write_text(to_csv(phrases), encoding="utf-8")
        print(f"{len(phrases)} фраз записано в {args.csv}: отдайте файл носителю кыргызского.")
    else:
        for p in phrases:
            print(f"{p.where}\t{p.ky}" + (f"\t({p.ru})" if p.ru else ""))
    return 0


def cmd_serve(args) -> int:
    import uvicorn

    from .web.app import create_app

    uvicorn.run(create_app(), host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="*")
    return 0


def cmd_dev(args) -> int:
    """Admin panel on localhost plus Telegram long polling: no public address needed."""
    import uvicorn

    from .channels.polling import TelegramPoller
    from .runtime import Runtime
    from .web.app import create_app

    settings = get_settings()
    init_db()
    business = _find(args.slug)
    if business is None:
        print("Компания не найдена. Создайте её: python -m joop create-business --slug ... --name ... --demo")
        return 1
    rt = Runtime(settings)
    rt.polled.add(business.id)  # its bot answers through this process: «Каналы» connects it without https
    poller = TelegramPoller(rt, business.id)
    poller.start()
    print(f"Панель: http://127.0.0.1:{args.port}/login (логин {business.slug})")
    if not business.telegram_bot_token:
        print("Вставьте токен бота в панели на странице «Каналы» — бот заработает без перезапуска.")
    try:
        uvicorn.run(create_app(settings, rt), host=args.host, port=args.port)
    finally:
        poller.stop()
    return 0


def cmd_chat(args) -> int:
    """Talk to the agent in the terminal, as a customer would. Needs only ANTHROPIC_API_KEY."""
    from .agent.engine import handle_incoming
    from .channels.base import IncomingMessage
    from .runtime import Runtime

    settings = get_settings()
    if not settings.model_key:
        print(f"Не задан {settings.model_key_name}. Добавьте ключ в файл .env (см. .env.example).")
        return 1
    init_db()
    business = _find(args.slug)
    if business is None:
        print("Компания не найдена.")
        return 1
    rt = Runtime(settings)
    print(f"Чат с ИИ-администратором «{business.name}». Пустая строка — выход.\n")
    n = 0
    while True:
        try:
            text = input("Клиент: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            break
        n += 1
        incoming = IncomingMessage("console", args.chat_id, "command" if text.startswith("/") else "text", text, "Тест", f"console:{args.chat_id}:{n}:{text[:20]}")
        with new_session() as s:
            b = s.get(Business, business.id)
            outcome = handle_incoming(s, b, incoming, rt.get_llm, base_url=rt.settings.public_base_url, get_altegio=rt.altegio)
            s.commit()
        if outcome.reply:
            print(f"ИИ: {outcome.reply}")
        for note in outcome.admin_notes:
            print("\n[уведомление администратору]\n" + note + "\n")
        if outcome.skipped:
            print(f"(без ответа: {outcome.skipped})")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("alembic.runtime.plugins").setLevel(logging.WARNING)  # seven setup lines above every report
    for noisy in ("httpx", "httpcore"):  # their INFO line prints the full URL, and bot tokens live in the path or query
        logging.getLogger(noisy).setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(prog="python -m joop", description="Joop AI: ИИ-администратор для бизнеса")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="создать или обновить таблицы базы данных").set_defaults(func=cmd_init_db)
    sub.add_parser("migrate", help="обновить схему базы данных до последней версии").set_defaults(func=cmd_init_db)
    p = sub.add_parser("make-migration", help="для разработчиков: миграция из изменений моделей")
    p.add_argument("message")
    p.set_defaults(func=cmd_make_migration)

    p = sub.add_parser("create-business", help="создать компанию и вход в панель")
    p.add_argument("--slug", required=True, help="логин компании латиницей, например aktish")
    p.add_argument("--name", help="название, например «Ак-Тиш Дент» (по умолчанию из профиля)")
    p.add_argument("--profile", help="YAML-профиль: прайс, вопросы, правила (см. business.dental.example.yaml)")
    p.add_argument("--niche", default="dental", choices=sorted(all_packs()), help="ниша: пакет из joop/niches")
    p.add_argument("--password", help="пароль панели (если не указать, спросит)")
    p.add_argument("--demo", action="store_true", help="добавить демо-прайс, врачей и окна")
    p.add_argument("--showcase", action="store_true",
                   help="для показа на своём компьютере: пример считается данными компании, страница записи открыта")
    p.set_defaults(func=cmd_create_business)

    p = sub.add_parser("import-profile", help="загрузить прайс, вопросы и правила из YAML")
    p.add_argument("--slug", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--keep", action="store_true", help="не удалять текущий прайс и вопросы")
    p.set_defaults(func=cmd_import_profile)

    p = sub.add_parser("set-password", help="сменить пароль панели")
    p.add_argument("--slug", required=True)
    p.add_argument("--password")
    p.set_defaults(func=cmd_set_password)

    sub.add_parser("gen-key", help="создать ключ шифрования токенов каналов").set_defaults(func=cmd_gen_key)
    sub.add_parser("encrypt-tokens", help="зашифровать уже сохранённые токены каналов").set_defaults(func=cmd_encrypt_tokens)

    p = sub.add_parser("check", help="проверить настройки сервера перед запуском")
    p.add_argument("--live", action="store_true", help="ещё и один короткий запрос к модели: работает ли ключ и есть ли баланс")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("backup", help="сделать резервную копию базы сейчас")
    p.add_argument("--to", default="", help="папка для копии (по умолчанию backups рядом с базой)")
    p.set_defaults(func=cmd_backup)
    p = sub.add_parser("restore-copy", help="расшифровать копию базы из Telegram основателя")
    p.add_argument("file", help="файл joop-ГГГГ-ММ-ДД.db.gz.enc")
    p.add_argument("--out", default="joop-restored.db", help="куда записать базу (файл не должен существовать)")
    p.set_defaults(func=cmd_restore_copy)
    p = sub.add_parser("ky-phrases", help="все готовые кыргызские фразы для проверки носителем")
    p.add_argument("--csv", default="", help="записать таблицу CSV для носителя (Excel, Google Таблицы)")
    p.set_defaults(func=cmd_ky_phrases)
    p = sub.add_parser("serve", help="запустить сервер (панель и вебхуки)")
    p.add_argument("--host", default="0.0.0.0")  # nosec B104 # a server in a container listens on every interface
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("dev", help="панель на компьютере + Telegram без публичного адреса")
    p.add_argument("--slug", required=True)
    p.add_argument("--host", default="127.0.0.1",
                   help="0.0.0.0 — панель и страница записи открываются и с телефона в той же сети Wi-Fi (demo.command)")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_dev)

    p = sub.add_parser("chat", help="поговорить с ИИ в терминале")
    p.add_argument("--slug", required=True)
    p.add_argument("--chat-id", default="console")
    p.set_defaults(func=cmd_chat)

    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
