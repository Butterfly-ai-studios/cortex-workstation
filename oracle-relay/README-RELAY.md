# WhatsApp Webhook Relay — public VM setup

Meta's WhatsApp Business Cloud API needs a **public HTTPS URL** for webhooks.
The Manager lives on a Windows PC (not public), so this tiny relay runs on
a small always-on public VM and forwards webhook events to the Manager over the
private Tailscale tunnel.

The relay holds **no customer data** and **no WhatsApp secrets** beyond the
three env vars below. It verifies, forwards, and forgets.

## 1. Meta app setup (one time, ~15 min, guided)

1. Go to https://developers.facebook.com/apps → **Create app** → type **Business**.
2. Add the **WhatsApp** product. Meta provisions a test phone number, or add
   your own WhatsApp Business number under *WhatsApp → API Setup*.
3. Note down:
   - **Phone number ID** (API Setup page) → goes in the Manager's
     `config.json` under `connectors.whatsapp.phone_number_id`.
   - **Permanent access token**: create a System User with `whatsapp_business_messaging`
     permission, generate a token → saved in the Manager vault
     (`agentworkstation:whatsapp:token`) via the dashboard Connectors view.
     Never paste it anywhere else.
   - **App secret** (App Settings → Basic) → `WHATSAPP_APP_SECRET` below (REQUIRED — the relay refuses to start without it).

## 2. Webhook configuration

1. In the Meta app: *WhatsApp → Configuration → Webhook* → **Edit**.
2. **Callback URL**: `https://<your-relay-domain>/webhook`
   (see §4 for HTTPS; the relay listens on plain HTTP behind it).
3. **Verify token**: invent a long random string, e.g.
   `python3 -c "import secrets; print(secrets.token_hex(24))"`.
   Put the SAME string in:
   - Meta's "Verify token" field, and
   - the relay's `WHATSAPP_VERIFY_TOKEN` env var, and
   - the Manager's vault `agentworkstation:whatsapp:verify`
     (dashboard Connectors view).
4. Click **Verify and save** — Meta sends a GET; the relay answers it.
5. **Subscribe** to the `messages` webhook field.

## 3. Relay install on the VM

```bash
# on the relay VM (has Python 3 already)
mkdir -p ~/wa-relay && cp relay.py ~/wa-relay/
cd ~/wa-relay

# env file (never commit this)
cat > .env <<'EOF'
WHATSAPP_VERIFY_TOKEN=<the string from step 2.3>
WHATSAPP_APP_SECRET=<app secret, or leave empty to skip signature checks>
RELAY_SECRET=<long random string, e.g. secrets.token_hex(32)>
MANAGER_URL=http://<manager-tailscale-ip>:24700/support/webhook
PORT=24701
EOF
```

The **same** `RELAY_SECRET` must also be in the Manager's `config.json`
under `support.relay_secret` (or the Manager's `RELAY_SECRET` env var) —
it is how the Manager knows a POST came from this relay.

The Manager's Tailscale IP: on the PC, `tailscale ip`. The relay VM must
be on the same tailnet.

### systemd unit (`/etc/systemd/system/wa-relay.service`)

```ini
[Unit]
Description=WhatsApp webhook relay -> Manager
After=network.target

[Service]
User=<you>
WorkingDirectory=/home/<you>/wa-relay
EnvironmentFile=/home/<you>/wa-relay/.env
ExecStart=/usr/bin/python3 /home/<you>/wa-relay/relay.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now wa-relay
sudo systemctl status wa-relay
```

## 4. HTTPS in front (required by Meta)

Meta only calls `https://` webhook URLs. Options on the VM:

- **nginx reverse proxy** (recommended, with a Let's Encrypt cert):

```nginx
server {
    listen 443 ssl;
    server_name <your-relay-domain>;
    # ... ssl_certificate lines ...

    location /webhook {
        proxy_pass http://127.0.0.1:24701/;
        proxy_set_header Host $host;
    }
}
```

- Then the Meta callback URL is `https://<your-relay-domain>/webhook`.

## 5. Testing

1. In Meta's webhook config, **Test** the subscription.
2. Send a WhatsApp message to the business number from your own phone.
3. The Manager's dashboard **Support** view should show the message in the
   inbox as a pending draft within seconds.
4. Approve it in the dashboard → the reply goes back through the Cloud API.

## 6. Security notes

- The relay ALWAYS verifies Meta's `X-Hub-Signature-256` (it refuses to
  start without `WHATSAPP_APP_SECRET`) and Meta verifies the relay
  (verify token) — both directions checked.
- The Manager only accepts relay POSTs carrying the correct `X-Relay-Secret`.
- No message text, phone numbers, or tokens are ever logged by the relay.
- To cut the flow: delete the webhook subscription in the Meta app, or
  `sudo systemctl stop wa-relay`.
