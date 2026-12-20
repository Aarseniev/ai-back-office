"""Small jobs for the owner: docker compose exec app python -m office.cli ..."""

import pathlib
import secrets
import sys

from . import collect, config, db, google, outputs, store, web

HELP = """  add-user EMAIL "NAME" finance|people|all   makes a login and shows the password once
  password EMAIL                             makes a new password and ends all sessions
  block EMAIL | unblock EMAIL                closes or opens a login
  users                                      shows all logins
  check                                      tests every connection"""


def new_password() -> tuple[str, str]:
    p = "-".join(secrets.token_hex(2) for _ in range(5))
    return p, web.hash_password(p)


def check() -> bool:
    good = True

    def say(name: str, on: object, test: object) -> None:
        nonlocal good
        if not on:
            print(f"{name:10} not connected")
            return
        try:
            result = test()  # type: ignore[operator]
            h = db.row("select ok, message from office.health where name = %s", (name.lower(),))
            ok = result is not False and (name.lower() not in ("mail", "drive") or not h or h["ok"])
            print(f"{name:10} {'ok' if ok else 'PROBLEM: ' + (h['message'] if h else '')}")
        except Exception as e:
            ok = False
            print(f"{name:10} PROBLEM: {str(e)[:200]}")
        good = good and ok

    def claude() -> None:
        import anthropic

        anthropic.Anthropic(max_retries=1, timeout=20).models.retrieve(config.MODEL)

    say("Database", True, lambda: db.row("select 1"))
    say("Claude", True, claude)
    say("Mail", config.IMAP_HOST, collect.mail)
    say("Drive", config.DRIVE_FOLDER_ID, collect.drive)
    say("Sheets", config.SHEET_ID, lambda: [google.sheet("GET", f"{t}!A1:A1") for t in outputs.TABS.values()])
    say("Telegram", config.TELEGRAM_TOKEN, telegram)
    return good


def telegram() -> None:
    r = outputs.httpx.post(f"{config.TELEGRAM_API}/bot{config.TELEGRAM_TOKEN}/sendMessage", timeout=15, json={"chat_id": config.TELEGRAM_CHAT, "text": "The office is connected. Alerts will come here."})
    if r.status_code != 200:
        raise RuntimeError("Telegram did not take the message. Check the token and the chat number.")


def demo_fill(folder: str) -> None:
    """Fills the template office of the public demo. Claude reads every file once, for real."""
    root = pathlib.Path(folder)
    plan = {
        "template": [
            "test/invoice-21.pdf", "test/invoice-25.pdf", "test/invoice-20.pdf", "test/invoice-18.pdf", "test/invoice-17.jpg", "test/invoice-23.jpg", "test/invoice-15.pdf", "test/invoice-24.pdf",
            "test/invoice-02.pdf", "test/invoice-03.pdf", "test/invoice-09.pdf", "test/invoice-10.jpg", "test/invoice-19.pdf", "test/invoice-11.jpg", "test/invoice-12.pdf", "test/invoice-01.pdf",
            "test/invoice-08.pdf", "test/invoice-05.jpg", "test/invoice-26.pdf", "test/receipt-04.pdf", "test/receipt-02.pdf", "test/receipt-05.pdf", "test/receipt-06.jpg", "test/receipt-07.pdf",
            "test/receipt-03.jpg", "test/cv-01.pdf", "test/cv-04.docx", "test/cv-06.pdf", "test/statement-01.pdf", "test/statement-04.pdf", "special/invoice-original.pdf", "special/wrong-total.pdf",
            "special/delivery-note.pdf", "special/invoice-sent-again.jpg"],
        "samples": [
            "test/receipt-01.jpg", "test/invoice-16.jpg", "test/invoice-06.pdf", "special/note-with-orders.pdf", "test/statement-02.pdf", "special/blurred-receipt.jpg", "test/cv-02.pdf",
            "test/invoice-04.jpg"],
    }
    if db.row("select 1 from office.documents where workspace = 'template' and status in ('done', 'review')") and "again" not in sys.argv:
        print("The demo office is already filled.")
        return
    db.rows("delete from office.documents where workspace in ('template', 'samples')")
    senders = ["billing@supplier.example", "", "scanner@cobblewick.example", ""]
    for ws, names in plan.items():
        for i, n in enumerate(names):
            mail = ws == "template" and senders[i % 4]
            d = store.add((root / n).read_bytes(), n.split("/")[-1], "mail" if mail else "upload", mail or "", ws)
            if ws == "samples":
                db.rows("update office.documents set status = 'aside' where id = %s", (d["id"],))
    print("Filled. The readers are at work now.")


def main(args: list[str]) -> int:
    match args:
        case ["add-user", email, name, ("finance" | "people" | "all") as sees]:
            p, h = new_password()
            if not db.row("insert into office.users (email, name, sees, password_hash) values (%s, %s, %s, %s) on conflict do nothing returning id", (email.strip().lower(), name, sees, h)):
                print("This email already has a login.")
                return 1
            print(f"Login for {name}, sees: {sees}\nPassword: {p}\nIt is shown only now.")
        case ["password", email]:
            p, h = new_password()
            u = db.row("update office.users set password_hash = %s where email = %s returning id", (h, email.strip().lower()))
            if not u:
                print("There is no login with this email.")
                return 1
            db.rows("delete from office.sessions where user_id = %s", (u["id"],))
            print(f"Password: {p}\nIt is shown only now.")
        case [("block" | "unblock") as do, email]:
            if not db.row("update office.users set blocked = %s where email = %s returning id", (do == "block", email.strip().lower())):
                print("There is no login with this email.")
                return 1
            print("Done.")
        case ["users"]:
            for u in db.rows("select email, name, sees, blocked from office.users order by email"):
                print(f"{u['email']:36} {u['name']:24} {u['sees']:8} {'blocked' if u['blocked'] else ''}")
        case ["check"]:
            return 0 if check() else 1
        case ["demo-fill", folder, *_] if config.DEMO:
            demo_fill(folder)
        case _:
            print(HELP)
            return 1
    return 0


if __name__ == "__main__":
    code = main(sys.argv[1:])
    db.close()
    sys.exit(code)
