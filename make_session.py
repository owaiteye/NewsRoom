"""Optional setup helper: creates TELEGRAM_SESSION_STRING for PRIVATE channels only.

NOTE: Public Telegram channels in config/sources.yaml are fetched over HTTPS
with NO login required. You only need this script if you add private channels
marked `private: true`.

SECURITY WARNING:
  A Telethon StringSession grants FULL access to the logged-in Telegram account
  (it is NOT read-only at the protocol level). Never share it with anyone, and
  prefer a dedicated secondary Telegram account if you ever use private channels.
  Revoke anytime: Telegram -> Settings -> Devices -> Terminate session.

Run:  pip install "telethon>=1.46,<2"  THEN  python make_session.py
"""
import getpass


def main():
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        print('First run:  pip install "telethon>=1.46,<2"')
        return
    api_id = input("API_ID: ").strip()
    api_hash = getpass.getpass("API_HASH (hidden): ").strip()
    phone = input("Phone (e.g. +2567XXXXXXXX): ").strip()
    with TelegramClient(StringSession(), int(api_id), api_hash) as client:
        client.start(phone=phone)
        me = client.get_me()
        print(f"\nLogged in as: {getattr(me, 'first_name', '?')} (@{getattr(me, 'username', '?')})")
        sess = client.session.save()
        print("\n==== COPY ONLY INTO YOUR OWN GITHUB ACTIONS SECRETS ====")
        print(sess)
        print("==== END (NEVER SHARE THIS STRING) ====\n")


if __name__ == "__main__":
    main()
