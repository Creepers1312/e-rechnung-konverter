import { useEffect, useMemo, useRef, useState } from "react";
import {
  backupContents,
  backupDownloadUrl,
  createBackup,
  deleteBackup,
  listBackups,
  restoreBackup,
  saveBackupConfig,
  uploadBackup,
} from "./api";
import type { BackupConfig, BackupContents, BackupInfo, BackupPart, BackupStatus, RestorePlan, RestoreRequest } from "./types";
import { describe, eur, fmtDateTime } from "./util";

const KIND: Record<string, string> = { auto: "automatisch", manual: "von Hand", upload: "hochgeladen" };
const PARTS: { id: BackupPart; label: string; hint: string }[] = [
  { id: "documents", label: "Archiv", hint: "erzeugte E-Rechnungen mit Datei" },
  { id: "review", label: "Zu prüfen", hint: "Prüfliste mit Original-PDF" },
  { id: "customers", label: "Käufer-Adressbuch", hint: "gelernte und aus SAP importierte Käufer" },
  { id: "companies", label: "Firmen", hint: "Stammdaten einer Firma samt Feldzuordnungen" },
  { id: "users", label: "Benutzer", hint: "Konten und Rollen" },
  { id: "settings", label: "Einstellungen", hint: "Eingänge und Kundenstamm-Import" },
];

function size(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toLocaleString("de-DE", { maximumFractionDigits: 1 })} MB`;
}

function message(err: unknown): string {
  return describe(err).join(" – ");
}

/** Admin: backups (create, schedule, download, upload) and restoring everything or selected records. */
export function Backups() {
  const [status, setStatus] = useState<BackupStatus | null>(null);
  const [config, setConfig] = useState<BackupConfig | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [restoring, setRestoring] = useState<BackupInfo | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const reload = () =>
    listBackups()
      .then((s) => {
        setStatus(s);
        setConfig((c) => c ?? s.config);
      })
      .catch((e) => setError(message(e)));
  useEffect(() => {
    void reload();
  }, []);

  async function run(action: () => Promise<string>) {
    setBusy(true);
    setError("");
    setInfo("");
    try {
      setInfo(await action());
      await reload();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  if (!status || !config) return <section>{error ? <div className="alert error">{error}</div> : <p className="muted">Lade …</p>}</section>;
  const last = status.last_auto;

  return (
    <div className="form">
      <section>
        <h2>Sicherung</h2>
        <p className="hint">
          Gesichert werden Archiv, „Zu prüfen“, Käufer-Adressbuch, Firmen mit Feldzuordnungen, Benutzer, Einstellungen und das
          Protokoll. Aus jeder Sicherung lässt sich alles oder nur Ausgewähltes zurückholen – vorher wird der aktuelle Stand
          automatisch gesichert. Ordner auf dem Server: <code>{status.directory}</code>
        </p>
        <div className="backup-actions">
          <label className="field">
            <span>Notiz (optional)</span>
            <input value={note} maxLength={150} placeholder="z. B. vor Umstellung" onChange={(e) => setNote(e.target.value)} />
          </label>
          <button
            className="primary inline"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                const name = await createBackup(note);
                setNote("");
                return `Sicherung ${name} angelegt.`;
              })
            }
          >
            {busy ? "Bitte warten …" : "Jetzt sichern"}
          </button>
          <button className="secondary" disabled={busy} onClick={() => fileInput.current?.click()} title="z. B. eine Sicherung vom alten Server">
            Sicherung hochladen
          </button>
          <input
            ref={fileInput}
            type="file"
            accept=".zip,application/zip"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) void run(async () => `Sicherung als ${await uploadBackup(f)} übernommen.`);
            }}
          />
        </div>
        {error && <div className="alert error" role="alert">{error}</div>}
        {info && <div className="alert info">{info}</div>}
      </section>

      <section>
        <h2>Tägliche Sicherung</h2>
        <div className="grid">
          <label className="field checkbox">
            <input type="checkbox" checked={config.enabled} onChange={(e) => setConfig({ ...config, enabled: e.target.checked })} />
            <span>Automatisch sichern</span>
          </label>
          <label className="field">
            <span>Uhrzeit ({status.timezone})</span>
            <input type="time" value={config.time} onChange={(e) => setConfig({ ...config, time: e.target.value })} />
          </label>
          <label className="field">
            <span>Automatische Sicherungen behalten</span>
            <input
              type="number"
              min={1}
              max={365}
              value={config.keep}
              onChange={(e) => setConfig({ ...config, keep: Number(e.target.value) })}
            />
          </label>
        </div>
        <p className="hint">
          Ältere automatische Sicherungen werden gelöscht; von Hand angelegte und hochgeladene bleiben.{" "}
          {last ? (
            last.ok ? (
              <>Letzte automatische Sicherung: {fmtDateTime(last.at)} ✓</>
            ) : (
              <span className="error-text">Letzte automatische Sicherung fehlgeschlagen ({fmtDateTime(last.at)}): {last.error}</span>
            )
          ) : (
            "Noch keine automatische Sicherung."
          )}
        </p>
        <button
          className="secondary"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              setConfig(await saveBackupConfig(config));
              return "Zeitplan gespeichert.";
            })
          }
        >
          Zeitplan speichern
        </button>
      </section>

      <section>
        <h2>Vorhandene Sicherungen ({status.backups.length})</h2>
        {status.backups.length === 0 ? (
          <p className="muted">Noch keine Sicherung vorhanden.</p>
        ) : (
          <div className="lines">
            <table className="backup-table">
              <thead>
                <tr>
                  <th>Zeitpunkt</th>
                  <th>Art</th>
                  <th>Notiz</th>
                  <th>Inhalt</th>
                  <th>Größe</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {status.backups.map((b) => (
                  <tr key={b.filename} className={b.error ? "inactive" : ""}>
                    <td title={b.filename} className="nowrap">{fmtDateTime(b.created_at)}</td>
                    <td>{KIND[b.kind] ?? b.kind}</td>
                    <td>{b.error ? <span className="error-text">{b.error}</span> : b.note || "–"}</td>
                    <td className="muted">
                      {b.error ? "–" : `${b.tables.documents ?? 0} Rechnungen · ${b.tables.customers ?? 0} Käufer · ${b.tables.users ?? 0} Benutzer`}
                    </td>
                    <td className="nowrap">{size(b.size)}</td>
                    <td className="actions">
                      <button className="secondary small" disabled={busy || !!b.error} onClick={() => setRestoring(b)}>
                        Wiederherstellen …
                      </button>
                      <a className="button secondary small" href={backupDownloadUrl(b.filename)} download>
                        Herunterladen
                      </a>
                      <button
                        className="secondary small"
                        disabled={busy}
                        onClick={() => {
                          if (window.confirm(`Sicherung vom ${fmtDateTime(b.created_at)} endgültig löschen?`))
                            void run(async () => {
                              await deleteBackup(b.filename);
                              return "Sicherung gelöscht.";
                            });
                        }}
                      >
                        Löschen
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {restoring && (
        <RestoreDialog
          backup={restoring}
          onClose={() => setRestoring(null)}
          onDone={(plan) => {
            setInfo(`Wiederhergestellt. Der vorherige Stand ist gesichert als ${plan.pre_backup}.`);
            void reload();
          }}
        />
      )}
    </div>
  );
}

type Mode = "off" | "all" | "pick";

interface Choice {
  mode: Record<BackupPart, Mode>;
  picked: Record<BackupPart, Set<string>>;
  dateFrom: string;
  dateTo: string;
  keepPasswords: boolean;
}

function emptyChoice(): Choice {
  const mode = {} as Record<BackupPart, Mode>;
  const picked = {} as Record<BackupPart, Set<string>>;
  for (const p of PARTS) {
    mode[p.id] = "off";
    picked[p.id] = new Set();
  }
  return { mode, picked, dateFrom: "", dateTo: "", keepPasswords: true };
}

function toRequest(c: Choice, dryRun: boolean): RestoreRequest {
  const parts = PARTS.map((p) => p.id).filter((p) => c.mode[p] !== "off");
  const list = (p: BackupPart) => (c.mode[p] === "pick" ? [...c.picked[p]].sort() : null);
  const pickDocs = c.mode.documents === "pick";
  return {
    parts,
    select: {
      documents: list("documents")?.map(Number) ?? null,
      review: list("review")?.map(Number) ?? null,
      customers: list("customers"),
      companies: list("companies"),
      users: list("users"),
      settings: list("settings"),
      keep_passwords: c.keepPasswords,
    },
    date_from: pickDocs && c.dateFrom ? c.dateFrom : null,
    date_to: pickDocs && c.dateTo ? c.dateTo : null,
    dry_run: dryRun,
  };
}

interface Row {
  key: string;
  label: string;
  detail: string;
}

function rowsOf(contents: BackupContents, part: BackupPart): Row[] {
  switch (part) {
    case "documents":
      return contents.documents.map((d) => ({
        key: String(d.id),
        label: `${d.invoice_number || "ohne Nummer"} – ${d.buyer_name}`,
        detail: `${fmtDateTime(d.created_at)} · ${d.seller_name} · ${eur(d.grand_total, d.currency || "EUR")}`,
      }));
    case "review":
      return contents.review.map((r) => ({
        key: String(r.id),
        label: `${r.invoice_number || r.source_name || "Eintrag"} – ${r.buyer_name}`,
        detail: `${fmtDateTime(r.created_at)} · ${r.status}`,
      }));
    case "customers":
      return contents.customers.map((c) => ({
        key: c.key,
        label: c.name,
        detail: [c.erp_id && `Kd.-Nr. ${c.erp_id}`, c.city, c.source === "sap" ? "SAP" : ""].filter(Boolean).join(" · "),
      }));
    case "companies":
      return contents.companies.map((c) => ({
        key: c.id,
        label: c.name || c.id,
        detail: `${c.vat_id} · ${c.field_links} Feldzuordnungen`,
      }));
    case "users":
      return contents.users.map((u) => ({
        key: u.username,
        label: u.username,
        detail: `${u.role === "admin" ? "Administrator" : "Benutzer"}${u.active ? "" : " · gesperrt"}`,
      }));
    case "settings":
      return contents.settings.map((s) => ({ key: s.key, label: s.label, detail: "" }));
  }
}

/** Choose what to bring back, preview, then restore (only after a preview of the same selection). */
function RestoreDialog({ backup, onClose, onDone }: { backup: BackupInfo; onClose: () => void; onDone: (plan: RestorePlan) => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [contents, setContents] = useState<BackupContents | null>(null);
  const [choice, setChoice] = useState<Choice>(emptyChoice);
  const [preview, setPreview] = useState<{ key: string; plan: RestorePlan } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    ref.current?.showModal();
    backupContents(backup.filename)
      .then(setContents)
      .catch((e) => setError(message(e)));
  }, [backup.filename]);

  const request = toRequest(choice, true);
  const key = JSON.stringify(request);
  const previewCurrent = preview?.key === key;
  const invalid = request.parts.length === 0 || PARTS.some((p) => choice.mode[p.id] === "pick" && choice.picked[p.id].size === 0 && !(p.id === "documents" && (choice.dateFrom || choice.dateTo)));

  const update = (fn: (c: Choice) => void) =>
    setChoice((c) => {
      const next: Choice = { ...c, mode: { ...c.mode }, picked: { ...c.picked } };
      fn(next);
      return next;
    });

  async function doPreview() {
    setBusy(true);
    setError("");
    try {
      setPreview({ key, plan: await restoreBackup(backup.filename, request) });
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  async function doRestore() {
    if (!window.confirm("Jetzt wiederherstellen? Der aktuelle Stand wird vorher gesichert.")) return;
    setBusy(true);
    setError("");
    try {
      const plan = await restoreBackup(backup.filename, { ...request, dry_run: false });
      onDone(plan);
      ref.current?.close();
    } catch (e) {
      setError(message(e));
      setPreview(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog ref={ref} className="modal wide" onClose={onClose} aria-labelledby="restore-title">
      <header className="modal-head">
        <h2 id="restore-title">Wiederherstellen aus der Sicherung vom {fmtDateTime(backup.created_at)}</h2>
        <button type="button" className="secondary" onClick={() => ref.current?.close()} aria-label="Schließen">
          ✕
        </button>
      </header>
      <div className="modal-body">
        {!contents && !error && <p className="muted">Lese Sicherung …</p>}
        {contents && (
          <>
            <p className="hint">
              Wählen Sie, was zurückgeholt werden soll. „Alles“ setzt den Teil ganz auf den Stand der Sicherung (auch neuere Einträge
              werden entfernt), „Auswählen“ holt nur die markierten Einträge zurück und lässt alles andere unverändert.
            </p>
            {PARTS.map((p) => {
              const rows = rowsOf(contents, p.id);
              const mode = choice.mode[p.id];
              return (
                <fieldset key={p.id} className="restore-part">
                  <legend>
                    {p.label} <span className="muted">({rows.length} in der Sicherung · {p.hint})</span>
                  </legend>
                  <div className="segmented small" role="radiogroup" aria-label={p.label}>
                    {(["off", "all", "pick"] as Mode[]).map((m) => (
                      <button
                        key={m}
                        type="button"
                        role="radio"
                        aria-checked={mode === m}
                        className={mode === m ? "active" : ""}
                        disabled={m !== "off" && rows.length === 0 && !(p.id === "documents" || p.id === "users")}
                        onClick={() => update((c) => (c.mode[p.id] = m))}
                      >
                        {m === "off" ? "nicht übernehmen" : m === "all" ? "alles" : "auswählen"}
                      </button>
                    ))}
                  </div>
                  {mode === "pick" && (
                    <Picker
                      rows={rows}
                      picked={choice.picked[p.id]}
                      onChange={(set) => update((c) => (c.picked[p.id] = set))}
                    />
                  )}
                  {mode === "pick" && p.id === "documents" && (
                    <div className="grid">
                      <label className="field">
                        <span>oder alle erzeugt von</span>
                        <input type="date" value={choice.dateFrom} onChange={(e) => update((c) => (c.dateFrom = e.target.value))} />
                      </label>
                      <label className="field">
                        <span>bis</span>
                        <input type="date" value={choice.dateTo} onChange={(e) => update((c) => (c.dateTo = e.target.value))} />
                      </label>
                    </div>
                  )}
                  {mode !== "off" && p.id === "users" && (
                    <label className="field checkbox">
                      <input type="checkbox" checked={choice.keepPasswords} onChange={(e) => update((c) => (c.keepPasswords = e.target.checked))} />
                      <span>Vorhandene Benutzer behalten ihr heutiges Passwort</span>
                    </label>
                  )}
                </fieldset>
              );
            })}
            {preview && previewCurrent && <PlanView plan={preview.plan} />}
          </>
        )}
      </div>
      <footer className="modal-foot">
        {error && <div className="alert error" role="alert">{error}</div>}
        {preview && !previewCurrent && <p className="hint">Die Auswahl wurde geändert – bitte erneut eine Vorschau erzeugen.</p>}
        <div className="modal-actions">
          <button type="button" className="secondary" onClick={() => ref.current?.close()}>
            Abbrechen
          </button>
          <button type="button" className="secondary" disabled={busy || !contents || invalid} onClick={() => void doPreview()}>
            {busy && !previewCurrent ? "Prüfe …" : "Vorschau"}
          </button>
          <button
            type="button"
            className="primary inline"
            disabled={busy || !previewCurrent || invalid}
            title={previewCurrent ? "" : "Erst die Vorschau ansehen"}
            onClick={() => void doRestore()}
          >
            {busy && previewCurrent ? "Stelle wieder her …" : "Wiederherstellen"}
          </button>
        </div>
      </footer>
    </dialog>
  );
}

function Picker({ rows, picked, onChange }: { rows: Row[]; picked: Set<string>; onChange: (s: Set<string>) => void }) {
  const [query, setQuery] = useState("");
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? rows.filter((r) => `${r.label} ${r.detail}`.toLowerCase().includes(q)) : rows;
  }, [rows, query]);
  const toggle = (key: string, on: boolean) => {
    const next = new Set(picked);
    if (on) next.add(key);
    else next.delete(key);
    onChange(next);
  };
  return (
    <div className="picker">
      <div className="picker-head">
        <input type="search" placeholder="Suchen …" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Einträge durchsuchen" />
        <button type="button" className="secondary small" onClick={() => onChange(new Set([...picked, ...shown.map((r) => r.key)]))}>
          Alle {query ? "Treffer " : ""}wählen
        </button>
        <button type="button" className="secondary small" onClick={() => onChange(new Set())} disabled={picked.size === 0}>
          Keine
        </button>
        <span className="muted">{picked.size} gewählt</span>
      </div>
      <ul className="picker-list">
        {shown.slice(0, 500).map((r) => (
          <li key={r.key}>
            <label>
              <input type="checkbox" checked={picked.has(r.key)} onChange={(e) => toggle(r.key, e.target.checked)} />
              <span>{r.label}</span>
              {r.detail && <small className="muted">{r.detail}</small>}
            </label>
          </li>
        ))}
        {shown.length > 500 && <li className="muted">… {shown.length - 500} weitere – bitte die Suche eingrenzen</li>}
        {shown.length === 0 && <li className="muted">Keine Einträge</li>}
      </ul>
    </div>
  );
}

function PlanView({ plan }: { plan: RestorePlan }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }), [plan]);
  const label = (id: string) => PARTS.find((p) => p.id === id)?.label ?? id;
  return (
    <div className="restore-plan" aria-live="polite" ref={ref}>
      <h3>Vorschau – es wird noch nichts geändert</h3>
      <table>
        <thead>
          <tr>
            <th>Teil</th>
            <th>ersetzt</th>
            <th>neu</th>
            <th>entfernt</th>
            <th>unverändert</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(plan.parts).map(([id, p]) => (
            <tr key={id}>
              <td>
                {label(id)}
                {p.records.length > 0 && (
                  <details>
                    <summary className="muted">betroffene Einträge</summary>
                    <ul>
                      {p.records.map((r, i) => (
                        <li key={i}>{r}</li>
                      ))}
                    </ul>
                  </details>
                )}
              </td>
              <td>{p.replaced}</td>
              <td>{p.added}</td>
              <td className={p.removed ? "error-text" : ""}>{p.removed}</td>
              <td className="muted">{p.unchanged}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {plan.warnings.length > 0 && (
        <ul className="hint-list">
          {plan.warnings.map((w) => (
            <li key={w}>⚠ {w}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
