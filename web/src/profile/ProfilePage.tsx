// User File editor + channel linking (Telegram, voice devices). The User File flows
// into every agent's system prompt via persona.builder (step 17), so
// edits here change the next turn's behavior.

import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  ApiError,
  integrations as integrationsApi,
  profile as profileApi,
  telegram,
  voice,
} from "../api/client";
import type {
  IntegrationCard,
  UserProfile,
  VoiceDevice,
  VoicePairCodeResponse,
} from "../api/types";

export function ProfilePage() {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [draftMd, setDraftMd] = useState("");
  const [draftTz, setDraftTz] = useState("UTC");
  const [draftPrefs, setDraftPrefs] = useState("{}");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const p = await profileApi.get();
      setProfile(p);
      setDraftMd(p.persona_md);
      setDraftTz(p.timezone);
      setDraftPrefs(JSON.stringify(p.preferences, null, 2));
    } catch (e) {
      setError(e instanceof ApiError ? String(e.detail) : String(e));
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    let prefs: Record<string, unknown>;
    try {
      prefs = JSON.parse(draftPrefs);
    } catch {
      setError("Preferences must be valid JSON.");
      setSaving(false);
      return;
    }
    try {
      const updated = await profileApi.patch({
        persona_md: draftMd,
        timezone: draftTz,
        preferences: prefs,
      });
      setProfile(updated);
    } catch (e) {
      setError(e instanceof ApiError ? String(e.detail) : String(e));
    } finally {
      setSaving(false);
    }
  }

  if (error && profile === null) {
    return <main className="page"><p className="error">{error}</p></main>;
  }
  if (profile === null) {
    return <main className="page"><p>Loading…</p></main>;
  }

  return (
    <main className="page">
      <h1>Your profile</h1>
      <p className="hint">
        These details are loaded into every agent's system prompt. The
        agent uses them for tone, routing, and grounding. Version bumps
        whenever you save.
      </p>
      <form onSubmit={onSubmit}>
        <label>
          About you (persona, free-form Markdown)
          <textarea
            value={draftMd}
            onChange={(e) => setDraftMd(e.target.value)}
            rows={10}
            placeholder="e.g. I'm Alice, a product manager based in NYC. I prefer concise answers and metric units."
          />
        </label>
        <label>
          Timezone (IANA)
          <input
            value={draftTz}
            onChange={(e) => setDraftTz(e.target.value)}
            placeholder="UTC"
          />
        </label>
        <label>
          Structured preferences (JSON object)
          <textarea
            value={draftPrefs}
            onChange={(e) => setDraftPrefs(e.target.value)}
            rows={6}
            spellCheck={false}
          />
        </label>
        <button type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save profile (bumps to v" + (profile.version + 1) + ")"}
        </button>
        {error && <p className="error">{error}</p>}
      </form>

      <h2>Channels</h2>
      <TelegramLinkButton />
      <VoiceDevices />

      <IntegrationCards />
    </main>
  );
}


function TelegramLinkButton() {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onMint() {
    setBusy(true);
    setError(null);
    try {
      const r = await telegram.mintLink();
      setUrl(r.url);
    } catch (e) {
      setError(
        e instanceof ApiError ? String(e.detail) : String(e),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <p>
        Link Telegram by tapping a freshly-minted deep link. The link is
        single-use and expires in 15 minutes.
      </p>
      <button onClick={onMint} disabled={busy}>
        {busy ? "Minting…" : "Mint Telegram link"}
      </button>
      {url && (
        <p>
          <a href={url} target="_blank" rel="noopener noreferrer">
            Open in Telegram →
          </a>
          <br />
          <small>{url}</small>
        </p>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}


// Pairing codes for voice devices, and the devices already paired.
function VoiceDevices() {
  const [devices, setDevices] = useState<VoiceDevice[]>([]);
  const [pairing, setPairing] = useState<VoicePairCodeResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof ApiError ? String(e.detail) : String(e));
    } finally {
      setBusy(false);
    }
  }

  const load = useCallback(async () => {
    setDevices(await voice.devices());
  }, []);

  useEffect(() => {
    load().catch((e) =>
      setError(e instanceof ApiError ? String(e.detail) : String(e)),
    );
  }, [load]);

  function onRemove(device: VoiceDevice) {
    if (!window.confirm(`Remove "${device.name}"? It will need to be paired again.`)) {
      return;
    }
    run(async () => {
      await voice.revoke(device.id);
      await load();
    });
  }

  return (
    <div>
      <h3>Voice devices</h3>
      <p>
        Talk to Wolfpaw from a paired device. Enter a pairing code on the
        device; each code works once.
      </p>
      <button
        onClick={() => run(async () => setPairing(await voice.mintPairCode()))}
        disabled={busy}
      >
        Get pairing code
      </button>
      {pairing && (
        <p>
          <code className="pair-code">{pairing.code}</code>
          <br />
          <small>Expires in {pairing.expires_in_minutes} minutes.</small>
        </p>
      )}
      {devices.length > 0 && (
        <table className="data">
          <thead>
            <tr><th>Device</th><th>Status</th><th>Last seen</th><th></th></tr>
          </thead>
          <tbody>
            {devices.map((device) => (
              <tr key={device.id}>
                <td>{device.name}</td>
                <td>{device.connected ? "Connected" : "Offline"}</td>
                <td>
                  {device.last_seen_at
                    ? new Date(device.last_seen_at).toLocaleString()
                    : "Never"}
                </td>
                <td>
                  <button className="danger" onClick={() => onRemove(device)} disabled={busy}>
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <button className="link-button" onClick={() => run(load)} disabled={busy}>
        Refresh devices
      </button>
      {error && <p className="error">{error}</p>}
    </div>
  );
}


// One card per configured framework integration (the Document Organizer
// today). API-key integrations show a paste field; the key is validated
// by the server and never shown again.
function IntegrationCards() {
  const [cards, setCards] = useState<IntegrationCard[]>([]);

  const load = useCallback(async () => {
    try {
      setCards(await integrationsApi.list());
    } catch {
      setCards([]);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  if (cards.length === 0) return null;
  return (
    <>
      <h2>Integrations</h2>
      {cards.map((card) => (
        <IntegrationCardView key={card.name} card={card} onChange={load} />
      ))}
    </>
  );
}

function IntegrationCardView({
  card,
  onChange,
}: {
  card: IntegrationCard;
  onChange: () => void;
}) {
  const [apiKey, setApiKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onConnect(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await integrationsApi.connectApiKey(card.name, apiKey);
      setApiKey("");
      onChange();
    } catch (err) {
      setError(err instanceof ApiError ? String(err.detail) : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function onDisconnect() {
    setBusy(true);
    setError(null);
    try {
      await integrationsApi.disconnect(card.name);
      onChange();
    } catch (err) {
      setError(err instanceof ApiError ? String(err.detail) : String(err));
    } finally {
      setBusy(false);
    }
  }

  const prefix =
    typeof card.display.key_prefix === "string" ? card.display.key_prefix : null;

  return (
    <div>
      <h3>{card.display_name}</h3>
      <p>{card.description}</p>
      {card.connected ? (
        <>
          <p>
            Connected{prefix ? ` with key ${prefix}…` : ""}.
          </p>
          <button onClick={onDisconnect} disabled={busy}>
            {busy ? "Working…" : "Disconnect"}
          </button>
        </>
      ) : card.auth_kind === "api_key" ? (
        <form onSubmit={onConnect}>
          <label>
            {card.api_key_label}
            <input
              type="password"
              autoComplete="off"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
          </label>
          <button type="submit" disabled={busy || apiKey.trim() === ""}>
            {busy ? "Checking…" : "Connect"}
          </button>
        </form>
      ) : (
        <p>Connect from your account settings.</p>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}
