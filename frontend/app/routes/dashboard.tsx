import { useState, useEffect, useCallback, useRef } from "react";
import type { ReactNode, SVGProps } from "react";
import { useSearchParams, useNavigate } from "react-router";
import { useAuth } from "../context/auth";

// ── Types ─────────────────────────────────────────────────────────────────────

type PillVariant = "default" | "green" | "red" | "blue" | "yellow";
type FilterType = "all" | "active" | "inactive";
type NavId = "overview" | "tokens" | "billing" | "audit-log" | "settings";
type ExpiryOption = "7 days" | "30 days" | "90 days" | "1 year" | "No expiration";
type BillingStatus = "success" | "cancelled" | null;

interface Token {
  id: number;
  name: string;
  prefix: string;
  scopes: string[];
  expiry: string | null;
  created: string;
  revokedAt?: string | null;
  lastUsed: string | null;
  active: boolean;
}

interface APIPATResponse {
  id: number;
  name: string;
  token_prefix: string;
  scopes: string[];
  expires_at: string | null;
  created_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  is_active: boolean;
}

interface APIPATPage {
  items: APIPATResponse[];
  total: number;
  page: number;
  size: number;
}

interface APIPATStatsResponse {
  total: number;
  active: number;
  inactive: number;
}

interface APIPATCreateResponse extends APIPATResponse {
  raw_token: string;
}

interface Scope {
  id: string;
  label: string;
  group: string;
}

interface NavItem {
  id: NavId;
  label: string;
  icon: keyof typeof icons;
}

interface FilterTypeItem {
  id: FilterType;
  label: string;
}

interface APIRequestStats {
  requests_today: number;
  daily_limit: number;
  requests_this_month: number;
  avg_latency_ms: number | null;
  latency_count: number;
}

interface Plan {
  id: number;
  name: string;
  display_name: string;
  api_quota: number | null;
  pat_limit: number | null;
  price_amount: number | null;
  is_self_serve: boolean;
  requires_sales_contact: boolean;
}

interface PendingCheckout {
  stripe_session_id: string;
  plan_name: string;
  created_at: string;
}

interface SubscriptionDetail {
  plan: Plan;
  effective_plan: Plan;
  status: "active" | "trialing" | "past_due" | "canceled" | "unpaid" | "incomplete" | "incomplete_expired" | null;
  current_period_start: string | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  scheduled_cancellation_date: string | null;
  pending_checkout: PendingCheckout | null;
}

// ── Icons ─────────────────────────────────────────────────────────────────────

interface IconProps extends SVGProps<SVGSVGElement> {
  d: string;
  size?: number;
  stroke?: string;
  fill?: string;
}

const Icon = ({ d, size = 16, stroke = "currentColor", fill = "none", ...p }: IconProps) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={fill}
    stroke={stroke} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" {...p}>
    <path d={d} />
  </svg>
);

const icons = {
  overview:     "M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  tokens:       "M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4",
  billing:      "M3 10h18M7 15h.01M11 15h2M5 5h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z",
  settings:     "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z",
  copy:         "M8 4H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-4-4h-6M14 4v4h4M10 12h4M10 16h4",
  trash:        "M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6",
  plus:         "M12 5v14M5 12h14",
  check:        "M20 6 9 17l-5-5",
  eye:          "M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
  eyeOff:       "M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24 M1 1l22 22",
  close:        "M18 6 6 18M6 6l12 12",
  warn:         "M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0zM12 9v4M12 17h.01",
  shield:       "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
  chevron:      "M9 18l6-6-6-6",
  chevronDown:  "M6 9l6 6 6-6",
  refresh:      "M1 4v6h6M23 20v-6h-6M20.49 9A9 9 0 0 0 5.64 5.64L1 10M23 14l-4.64 4.36A9 9 0 0 1 3.51 15",
  alertCircle:  "M12 22c5.523 0 10-4.477 10-10S17.523 2 12 2 2 6.477 2 12s4.477 10 10 10zM12 8v4M12 16h.01",
  auditLog:     "M9 12l2 2 4-4M7 4H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-2M9 4h6a1 1 0 0 1 0 2H9a1 1 0 0 1 0-2z",
  login:        "M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3",
  logout:       "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9",
  filter:       "M22 3H2l8 9.46V19l4 2v-8.54L22 3z",
  clock:        "M12 22c5.523 0 10-4.477 10-10S17.523 2 12 2 2 6.477 2 12s4.477 10 10 10zM12 6v6l4 2",
  key:          "M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4",
  user:         "M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  trendUp:      "M23 6l-9.5 9.5-5-5L1 18M17 6h6v6",
} as const;

// ── Helpers ───────────────────────────────────────────────────────────────────

function expiryDays(expiry: ExpiryOption): number | null {
  if (expiry === "No expiration") return null;
  if (expiry === "1 year") return 365;
  return parseInt(expiry);
}

function formatDate(iso: string | null): string {
  if (!iso) return "Never";
  return new Date(iso).toISOString().split("T")[0];
}

function formatRelative(iso: string | null): string {
  if (!iso) return "Never";
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "Just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days}d ago`;
  return formatDate(iso);
}

function formatDateTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short" })
    + " " + d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function statusColor(code: number): string {
  if (code < 300) return "text-emerald-500";
  if (code < 500) return "text-amber-500";
  return "text-red-400";
}

function mapAPIToken(t: APIPATResponse): Token {
  return {
    id: t.id,
    name: t.name,
    prefix: t.token_prefix,
    scopes: t.scopes,
    expiry: t.expires_at ? formatDate(t.expires_at) : null,
    created: formatDate(t.created_at),
    lastUsed: formatRelative(t.last_used_at),
    active: t.is_active,
    revokedAt: t.revoked_at ? formatDate(t.revoked_at) : null,
  };
}

const SCOPES: Scope[] = [
  { id: "inference:basic", label: "Basic Inference", group: "Inference" },
];

const EXPIRY_OPTIONS: ExpiryOption[] = ["7 days", "30 days", "90 days", "1 year", "No expiration"];

const NAV: NavItem[] = [
  { id: "overview",  label: "Overview",      icon: "overview" },
  { id: "tokens",    label: "Access Tokens", icon: "tokens" },
  { id: "audit-log", label: "Audit Log",     icon: "auditLog" },
  { id: "billing",   label: "Billing",       icon: "billing" },
  { id: "settings",  label: "Settings",      icon: "settings" },
];

// ── Spinner ───────────────────────────────────────────────────────────────────

function Spinner() {
  return (
    <div className="flex items-center justify-center py-16 gap-3 text-gray-400">
      <svg className="w-4 h-4 animate-spin" viewBox="0 0 24 24" fill="none">
        <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
        <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
      </svg>
      <span className="text-sm mono">Loading…</span>
    </div>
  );
}

// ── Sub-components ────────────────────────────────────────────────────────────

interface PillProps { children: ReactNode; variant?: PillVariant; }
function Pill({ children, variant = "default" }: PillProps) {
  const styles: Record<PillVariant, string> = {
    default: "bg-gray-100 text-gray-500",
    green:   "bg-emerald-50 text-emerald-600",
    red:     "bg-red-50 text-red-500",
    blue:    "bg-blue-50 text-blue-600",
    yellow:  "bg-amber-50 text-amber-600",
  };
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium mono ${styles[variant]}`}>
      {children}
    </span>
  );
}

interface CopyButtonProps { value: string; onFailed?: () => void; }
function CopyButton({ value, onFailed }: CopyButtonProps) {
  const [copied, setCopied] = useState(false);
  const handle = () => {
    if (navigator.clipboard === undefined) { onFailed?.(); return; }
    navigator.clipboard?.writeText(value).catch(() => { onFailed?.(); });
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };
  return (
    <button onClick={handle} title="Copy to clipboard"
      className={`flex items-center gap-1.5 text-xs px-2.5 py-1.5 rounded-lg border transition-all duration-200 mono font-medium cursor-pointer ${
        copied ? "border-emerald-200 bg-emerald-50 text-emerald-600" : "border-gray-200 bg-white text-gray-500 hover:border-gray-300 hover:text-gray-700"
      }`}>
      <Icon d={copied ? icons.check : icons.copy} size={13} />
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

interface ModalProps { show: boolean; onClose: () => void; children: ReactNode; }
function Modal({ show, onClose, children }: ModalProps) {
  useEffect(() => {
    document.body.style.overflow = show ? "hidden" : "";
    return () => { document.body.style.overflow = ""; };
  }, [show]);
  if (!show) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/30 backdrop-blur-sm" onClick={onClose} />
      <div className="relative z-10 bg-white rounded-2xl shadow-2xl shadow-gray-900/20 w-full max-w-lg border border-gray-100 animate-modal">
        {children}
      </div>
    </div>
  );
}

// ── Token row ─────────────────────────────────────────────────────────────────

interface TokenRowProps { token: Token; onRevoke: (id: number) => void; }
function TokenRow({ token, onRevoke }: TokenRowProps) {
  const isExpired = !!token.expiry && new Date(token.expiry) < new Date();
  return (
    <div className={`group border rounded-2xl p-5 transition-all duration-200 ${
      isExpired || !token.active
        ? "border-gray-100 bg-gray-50/50 opacity-70"
        : "border-gray-100 bg-white hover:border-gray-200 hover:shadow-md hover:shadow-gray-100"
    }`}>
      <div className="flex items-start justify-between gap-4">
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2.5 mb-2 flex-wrap">
            <span className="font-medium text-gray-950 text-sm">{token.name}</span>
            {!token.active || isExpired
              ? <Pill variant="red">{isExpired ? "Expired" : "Revoked"}</Pill>
              : <Pill variant="green">Active</Pill>}
          </div>
          <div className="flex items-center gap-2 mb-3">
            <code className="mono text-xs text-gray-500 bg-gray-50 border border-gray-100 rounded-lg px-3 py-1.5 tracking-wider">
              {token.prefix}••••••••••••••••••••••••••••••••••••
            </code>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-gray-400 mono mb-3">
            <span>Created {token.created}</span>
            <span className="text-gray-200">·</span>
            <span>Last used: {token.lastUsed}</span>
            <span className="text-gray-200">·</span>
            <span className={isExpired ? "text-red-400" : ""}>
              {token.expiry ? `Expires ${token.expiry}` : "No expiration"}
            </span>
            {token.revokedAt && (<><span className="text-gray-200">·</span><span className="text-red-400">Revoked at: {token.revokedAt}</span></>)}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {token.scopes.map((s) => <Pill key={s} variant="blue">{s}</Pill>)}
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {token.active && !isExpired && (
            <button onClick={() => onRevoke(token.id)}
              className="flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-lg border border-gray-200 text-gray-400 hover:border-red-200 hover:bg-red-50 hover:text-red-500 transition-all duration-200 mono cursor-pointer">
              <Icon d={icons.trash} size={13} />
              Revoke
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// ── Create Token Wizard ───────────────────────────────────────────────────────

interface CreateTokenModalProps { show: boolean; onClose: () => void; onCreated: (token: Token) => void; }
function CreateTokenModal({ show, onClose, onCreated }: CreateTokenModalProps) {
  const [step, setStep] = useState<1 | 2>(1);
  const [name, setName] = useState("");
  const [selectedScopes, setSelectedScopes] = useState<string[]>([]);
  const [expiry, setExpiry] = useState<ExpiryOption>("90 days");
  const [rawToken, setRawToken] = useState("");
  const [showFull, setShowFull] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failedCopy, setFailedCopy] = useState(false);

  const reset = () => { setStep(1); setName(""); setSelectedScopes([]); setExpiry("90 days"); setRawToken(""); setShowFull(false); setLoading(false); setError(null); setFailedCopy(false); };
  const handleClose = () => { reset(); onClose(); };

  const handleCreate = async () => {
    setLoading(true); setError(null);
    try {
      const res = await fetch("/api/tokens", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "include",
        body: JSON.stringify({ name, scopes: selectedScopes, expires_in_days: expiryDays(expiry) }) });
      if (!res.ok) { const body = await res.json().catch(() => ({})); setError(body.detail ?? "Failed to create token"); return; }
      const data: APIPATCreateResponse = await res.json();
      setRawToken(data.raw_token); setStep(2); onCreated(mapAPIToken(data));
    } catch { setError("Network error. Please try again."); } finally { setLoading(false); }
  };

  const toggleScope = (id: string) => setSelectedScopes((prev) => prev.includes(id) ? prev.filter((s) => s !== id) : [...prev, id]);
  const grouped = SCOPES.reduce<Record<string, Scope[]>>((acc, s) => { (acc[s.group] = acc[s.group] ?? []).push(s); return acc; }, {});

  return (
    <Modal show={show} onClose={handleClose}>
      {step === 1 && (<>
        <div className="flex items-center justify-between px-6 pt-6 pb-5 border-b border-gray-100">
          <div><h2 className="font-semibold text-gray-950 text-base">New access token</h2><p className="text-xs text-gray-400 mt-0.5 mono">Tokens authenticate API requests on your behalf</p></div>
          <button onClick={handleClose} className="text-gray-400 hover:text-gray-600 transition-colors cursor-pointer"><Icon d={icons.close} size={18} /></button>
        </div>
        <div className="px-6 py-5 space-y-5 max-h-[60vh] overflow-y-auto">
          {error && (<div className="flex items-center gap-2 bg-red-50 border border-red-100 rounded-xl px-4 py-3"><Icon d={icons.alertCircle} size={14} stroke="#ef4444" /><p className="text-xs text-red-600">{error}</p></div>)}
          <div>
            <label className="block text-xs font-medium text-gray-700 mono mb-1.5 uppercase tracking-widest">Token name</label>
            <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. CI/CD Pipeline, Dev Environment"
              className="w-full text-sm border border-gray-200 rounded-xl px-4 py-2.5 text-gray-900 placeholder-gray-300 focus:outline-none focus:ring-2 focus:ring-gray-900/10 focus:border-gray-400 transition-all mono" />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-700 mono mb-1.5 uppercase tracking-widest">Expiration</label>
            <div className="flex flex-wrap gap-2">
              {EXPIRY_OPTIONS.map((opt) => (<button key={opt} onClick={() => setExpiry(opt)}
                className={`text-xs px-3 py-1.5 rounded-lg border mono transition-all duration-150 cursor-pointer ${expiry === opt ? "bg-gray-950 text-white border-gray-950" : "bg-white text-gray-500 border-gray-200 hover:border-gray-400"}`}>{opt}</button>))}
            </div>
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-700 mono mb-2 uppercase tracking-widest">Scopes</label>
            <div className="space-y-4">
              {Object.entries(grouped).map(([group, scopes]) => (<div key={group}>
                <p className="text-xs text-gray-400 mono mb-2">{group}</p>
                <div className="space-y-1.5">
                  {scopes.map((scope) => { const checked = selectedScopes.includes(scope.id); return (
                    <label key={scope.id} className={`flex items-center gap-3 rounded-xl px-3.5 py-2.5 cursor-pointer border transition-all duration-150 ${checked ? "border-gray-900 bg-gray-950/5" : "border-gray-100 hover:border-gray-200 bg-white"}`}>
                      <div className={`w-4 h-4 rounded-md border flex items-center justify-center shrink-0 transition-all duration-150 ${checked ? "bg-gray-950 border-gray-950" : "border-gray-300"}`}>
                        {checked && <Icon d={icons.check} size={10} stroke="white" strokeWidth={2.5} />}
                      </div>
                      <div><span className="text-sm text-gray-800 font-medium">{scope.label}</span><span className="text-xs text-gray-400 mono ml-2">{scope.id}</span></div>
                      <input type="checkbox" className="sr-only" checked={checked} onChange={() => toggleScope(scope.id)} />
                    </label>
                  ); })}
                </div>
              </div>))}
            </div>
          </div>
        </div>
        <div className="px-6 py-4 border-t border-gray-100 flex items-center justify-between gap-3">
          <button onClick={handleClose} className="text-sm text-gray-400 hover:text-gray-600 transition-colors cursor-pointer">Cancel</button>
          <button onClick={handleCreate} disabled={!name.trim() || selectedScopes.length === 0 || loading}
            className="flex items-center gap-2 bg-gray-950 text-white text-sm font-medium px-5 py-2.5 rounded-xl hover:bg-gray-800 disabled:opacity-30 disabled:cursor-not-allowed transition-all cursor-pointer">
            {loading ? "Generating…" : "Generate token →"}
          </button>
        </div>
      </>)}
      {step === 2 && (<>
        <div className="flex items-center justify-between px-6 pt-6 pb-5 border-b border-gray-100">
          <div><h2 className="font-semibold text-gray-950 text-base">Token created</h2><p className="text-xs text-gray-400 mt-0.5 mono">{name}</p></div>
        </div>
        <div className="px-6 py-6 space-y-5">
          <div className="flex gap-3 bg-amber-50 border border-amber-100 rounded-xl p-4">
            <Icon d={icons.warn} size={16} stroke="#d97706" className="shrink-0 mt-0.5" />
            <p className="text-xs text-amber-700 leading-relaxed"><strong>Make sure to copy your token now.</strong> You won't be able to see it again after closing this window.</p>
          </div>
          <div>
            <div className="flex items-center justify-between mb-2">
              <label className="text-xs font-medium text-gray-700 mono uppercase tracking-widest">Your new token</label>
              <button onClick={() => setShowFull((v) => !v)} className="flex items-center gap-1 text-xs text-gray-400 hover:text-gray-600 transition-colors mono">
                <Icon d={showFull ? icons.eyeOff : icons.eye} size={13} />{showFull ? "Hide" : "Reveal"}
              </button>
            </div>
            <div className="flex items-center gap-2">
              <div className="flex-1 bg-gray-950 rounded-xl px-4 py-3 border border-gray-800">
                <code className="mono text-xs text-emerald-400 break-all tracking-wider">{showFull ? rawToken : rawToken.slice(0, 12) + "•".repeat(32)}</code>
              </div>
              <CopyButton value={rawToken} onFailed={() => { setFailedCopy(true); setShowFull(true); }} />
            </div>
            {failedCopy && <p className="text-xs text-red-500">Failed to copy. Please try copying manually.</p>}
          </div>
          <div className="bg-gray-50 rounded-xl p-4 space-y-2">
            <div className="flex justify-between text-xs"><span className="text-gray-400 mono">Expiration</span><span className="text-gray-700 mono">{expiry}</span></div>
            <div className="flex justify-between text-xs"><span className="text-gray-400 mono">Scopes</span><span className="text-gray-700 mono">{selectedScopes.length} selected</span></div>
          </div>
        </div>
        <div className="px-6 py-4 border-t border-gray-100">
          <button onClick={handleClose} className="w-full bg-gray-950 text-white text-sm font-medium py-2.5 rounded-xl hover:bg-gray-800 transition-colors cursor-pointer">Done</button>
        </div>
      </>)}
    </Modal>
  );
}

// ── Revoke confirm ────────────────────────────────────────────────────────────

interface RevokeModalProps { show: boolean; onClose: () => void; onConfirm: () => void; loading: boolean; }
function RevokeModal({ show, onClose, onConfirm, loading }: RevokeModalProps) {
  return (
    <Modal show={show} onClose={onClose}>
      <div className="p-6">
        <div className="w-10 h-10 bg-red-50 rounded-xl flex items-center justify-center mb-4"><Icon d={icons.trash} size={18} stroke="#ef4444" /></div>
        <h2 className="font-semibold text-gray-950 mb-2">Revoke this token?</h2>
        <p className="text-sm text-gray-500 leading-relaxed mb-6">Any scripts or applications using this token will immediately lose access. This cannot be undone.</p>
        <div className="flex gap-3">
          <button onClick={onClose} disabled={loading} className="flex-1 border border-gray-200 text-gray-600 text-sm font-medium py-2.5 rounded-xl hover:bg-gray-50 transition-colors disabled:opacity-50 cursor-pointer disabled:cursor-not-allowed">Cancel</button>
          <button onClick={onConfirm} disabled={loading} className="flex-1 bg-red-500 text-white text-sm font-medium py-2.5 rounded-xl hover:bg-red-600 transition-colors disabled:opacity-50 cursor-pointer disabled:cursor-not-allowed">
            {loading ? "Revoking…" : "Revoke token"}
          </button>
        </div>
      </div>
    </Modal>
  );
}

// ── Sidebar ───────────────────────────────────────────────────────────────────

interface SidebarProps { active: NavId; setActive: (id: NavId) => void; }
function Sidebar({ active, setActive }: SidebarProps) {
  return (
    <aside className="w-56 shrink-0 border-r border-gray-100 flex flex-col bg-white">
      <div className="px-5 py-5 border-b border-gray-100 flex items-center gap-2.5">
        <div className="w-7 h-7 bg-black rounded-lg flex items-center justify-center">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="white"><path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" /></svg>
        </div>
        <span className="font-semibold text-sm text-gray-950">Volta</span>
      </div>
      <nav className="flex-1 px-3 py-4 space-y-0.5">
        {NAV.map((n) => (
          <button key={n.id} onClick={() => setActive(n.id)}
            className={`w-full flex items-center gap-3 px-3 py-2 rounded-xl text-sm transition-all duration-150 text-left ${
              active === n.id ? "bg-gray-100 text-gray-900 font-medium" : "text-gray-400 hover:text-gray-700 hover:bg-gray-50"}`}>
            <Icon d={icons[n.icon]} size={15} />{n.label}
          </button>
        ))}
      </nav>
      <div className="px-3 pb-4 pt-3 border-t border-gray-100">
        <div className="flex items-center gap-3 px-3 py-2 rounded-xl hover:bg-gray-50 cursor-pointer transition-colors">
          <div className="w-7 h-7 rounded-full bg-gray-900 text-white text-xs font-medium flex items-center justify-center mono shrink-0">IK</div>
          <div className="flex-1 min-w-0">
            <p className="text-xs font-medium text-gray-900 truncate">Igor K.</p>
            <p className="text-xs text-gray-400 truncate mono">igor@volta.io</p>
          </div>
        </div>
      </div>
    </aside>
  );
}

// ── Tokens page ───────────────────────────────────────────────────────────────

function TokensPage() {
  const [tokens, setTokens] = useState<Token[]>([]);
  const [loadingTokens, setLoadingTokens] = useState(true);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [revokeId, setRevokeId] = useState<number | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [filter, setFilter] = useState<FilterType>("all");
  const [hasMore, setHasMore] = useState(false);
  const [totalCount, setTotalCount] = useState(0);
  const [activeCount, setActiveCount] = useState(0);
  const [inactiveCount, setInactiveCount] = useState(0);
  const { user, loading: authLoading } = useAuth();
  const userIsActive = !authLoading && (user !== null) && user.is_active;
  const [resendSent, setResendSent] = useState(false);
  const pageRef = useRef(1);
  const SIZE = 10;

  const fetchCounts = useCallback(async () => {
    if (!userIsActive || authLoading) return;
    try {
      const res = await fetch(`/api/tokens/stats`, { credentials: "include" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: APIPATStatsResponse = await res.json();
      setTotalCount(data.total); setActiveCount(data.active); setInactiveCount(data.inactive);
    } catch {}
  }, [userIsActive, authLoading]);

  const fetchTokens = useCallback(async (reset = false, nextFilter = filter) => {
    if (authLoading) return;
    if (!userIsActive) { setLoadingTokens(false); return; }
    setLoadingTokens(true); setFetchError(null);
    const targetPage = reset ? 1 : pageRef.current;
    try {
      const res = await fetch(`/api/tokens?status=${nextFilter}&page=${targetPage}&size=${SIZE}`, { credentials: "include" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: APIPATPage = await res.json();
      const mapped = data.items.map(mapAPIToken);
      setTokens((prev) => reset ? mapped : [...prev, ...mapped]);
      setHasMore(data.items.length === SIZE);
      pageRef.current = targetPage + 1;
    } catch { setFetchError("Failed to load tokens. Please try again."); } finally { setLoadingTokens(false); }
  }, [filter, userIsActive, authLoading]);

  useEffect(() => { if (authLoading) return; fetchCounts(); }, [fetchCounts, authLoading]);
  useEffect(() => { if (authLoading) return; fetchTokens(true, filter); }, [filter, authLoading]);

  const handleCreated = (token: Token) => { setTokens((prev) => [token, ...prev]); fetchCounts(); };
  const handleRevoke = async () => {
    if (revokeId === null) return;
    setRevoking(true);
    try {
      const res = await fetch(`/api/tokens/${revokeId}`, { method: "DELETE", credentials: "include" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setTokens((prev) => prev.map((t) => (t.id === revokeId ? { ...t, active: false } : t)));
      setRevokeId(null); fetchCounts();
    } catch {} finally { setRevoking(false); }
  };

  const FILTERS: FilterTypeItem[] = [{ id: "all", label: "All" }, { id: "active", label: "Active" }, { id: "inactive", label: "Inactive" }];
  if (authLoading) return <Spinner />;

  return (
    <div className="max-w-3xl mx-auto py-10 px-8">
      {!userIsActive && (
        <div className="mb-8 rounded-2xl border border-amber-200 bg-amber-50 overflow-hidden">
          <div className="flex items-start gap-4 p-5">
            <div className="w-9 h-9 rounded-xl bg-amber-100 flex items-center justify-center shrink-0 mt-0.5"><Icon d={icons.warn} size={18} stroke="#d97706" /></div>
            <div className="flex-1">
              <p className="text-sm font-semibold text-amber-900 mb-1">Email verification required</p>
              <p className="text-xs text-amber-700 leading-relaxed">Your account is not yet active. Please verify your email address to create, view, and manage personal access tokens. Check your inbox for a verification link.</p>
            </div>
          </div>
          <div className="border-t border-amber-200 px-5 py-3 bg-amber-100/40 flex items-center justify-between">
            <span className="text-xs text-amber-600 mono">Token management is disabled until your account is verified.</span>
            <button onClick={async () => { await fetch("/auth/resend-verification", { method: "POST", credentials: "include" }); setResendSent(true); }}
              disabled={resendSent} className="cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed">
              {resendSent ? "Email sent ✓" : "Resend email →"}
            </button>
          </div>
        </div>
      )}
      <div className="flex items-start justify-between mb-8 gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-gray-950 mb-1">Access Tokens</h1>
          <p className="text-sm text-gray-400 font-light leading-relaxed max-w-md">Personal access tokens function like passwords — use them to authenticate with the Volta API or SDK from your scripts and applications.</p>
        </div>
        <button onClick={() => setShowCreate(true)} disabled={!userIsActive}
          className="shrink-0 flex items-center gap-2 bg-gray-950 text-white text-sm font-medium px-4 py-2.5 rounded-xl hover:bg-gray-800 transition-colors whitespace-nowrap cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
          <Icon d={icons.plus} size={14} stroke="white" />New token
        </button>
      </div>
      <div className="grid grid-cols-3 gap-3 mb-6">
        {([{ label: "Total tokens", value: totalCount }, { label: "Active", value: activeCount }, { label: "Inactive", value: inactiveCount }] as const).map(({ label, value }) => (
          <div key={label} className="border border-gray-100 rounded-xl p-4 bg-white">
            <p className="text-xs text-gray-400 mono mb-1">{label}</p>
            <p className="text-2xl font-semibold tracking-tight text-gray-950">{value}</p>
          </div>
        ))}
      </div>
      <div className="flex gap-3 bg-blue-50/60 border border-blue-100 rounded-xl p-4 mb-6">
        <Icon d={icons.shield} size={15} stroke="#3b82f6" className="shrink-0 mt-0.5" />
        <p className="text-xs text-blue-600 leading-relaxed">Treat your tokens like passwords. Never share them or check them into version control. Revoke any token you suspect has been compromised.</p>
      </div>
      <div className="flex items-center gap-1 mb-5 bg-gray-50 rounded-xl p-1 w-fit border border-gray-100">
        {FILTERS.map((f) => (
          <button key={f.id} onClick={() => setFilter(f.id)}
            className={`text-xs px-3 py-1.5 rounded-lg mono capitalize transition-all duration-150 cursor-pointer ${filter === f.id ? "bg-white text-gray-900 shadow-sm font-medium border border-gray-200" : "text-gray-400 hover:text-gray-600"}`}>
            {f.label}
          </button>
        ))}
      </div>
      <div className="space-y-3">
        {loadingTokens && tokens.length === 0 && <Spinner />}
        {!loadingTokens && fetchError && (
          <div className="flex items-center justify-between bg-red-50 border border-red-100 rounded-xl px-5 py-4">
            <div className="flex items-center gap-2"><Icon d={icons.alertCircle} size={15} stroke="#ef4444" /><p className="text-sm text-red-600">{fetchError}</p></div>
            <button onClick={() => fetchTokens(true, filter)} className="flex items-center gap-1.5 text-xs text-red-500 hover:text-red-700 mono cursor-pointer"><Icon d={icons.refresh} size={13} />Retry</button>
          </div>
        )}
        {!loadingTokens && !fetchError && userIsActive && tokens.length === 0 && (
          <div className="text-center py-16 text-gray-400">
            <div className="w-12 h-12 rounded-2xl bg-gray-100 flex items-center justify-center mx-auto mb-3"><Icon d={icons.tokens} size={20} stroke="#d1d5db" /></div>
            <p className="text-sm font-medium text-gray-300 mono">No tokens</p>
          </div>
        )}
        {!loadingTokens && !fetchError && userIsActive && tokens.map((token) => (<TokenRow key={token.id} token={token} onRevoke={(id) => setRevokeId(id)} />))}
      </div>
      {hasMore && !loadingTokens && userIsActive && (
        <button onClick={() => fetchTokens(false)} className="w-full mt-4 text-sm text-gray-500 hover:text-gray-700 cursor-pointer transition-colors mono flex items-center justify-center gap-1.5">Load more</button>
      )}
      <CreateTokenModal show={showCreate} onClose={() => setShowCreate(false)} onCreated={handleCreated} />
      <RevokeModal show={!!revokeId} onClose={() => setRevokeId(null)} onConfirm={handleRevoke} loading={revoking} />
    </div>
  );
}

// ── Audit Log page ────────────────────────────────────────────────────────────

type AuditCategory = "all" | "pat" | "auth" | "account" | "billing";
type AuditEventType = "pat.created" | "pat.revoked" | "auth.login" | "auth.login_failed" | "auth.logout" | "auth.oauth_login" | "account.email_verified" | "account.password_changed" | "account.verification_resent" | "billing.subscription_activated" | "billing.checkout_initiated" | "billing.subscription_updated" | "billing.subscription_canceled" | "billing.plan_changed" | "billing.checkout_canceled" | "billing.subscription_reactivated" | "billing.sales_inquiry";

interface AuditLogEntry { id: number; event: AuditEventType; ip: string | null; user_agent: string | null; metadata: Record<string, string> | null; created_at: string; }
interface AuditLogPage { items: AuditLogEntry[]; total: number; page: number; size: number; }

type EventConfig = { label: string; icon: keyof typeof icons; iconColor: string; bgColor: string; category: Exclude<AuditCategory, "all">; };
const EVENT_CONFIG: Record<AuditEventType, EventConfig> = {
  "pat.created":                 { label: "Token created",             icon: "key",    iconColor: "#3b82f6", bgColor: "bg-blue-50",    category: "pat" },
  "pat.revoked":                 { label: "Token revoked",             icon: "key",    iconColor: "#ef4444", bgColor: "bg-red-50",     category: "pat" },
  "auth.login":                  { label: "Signed in",                 icon: "login",  iconColor: "#10b981", bgColor: "bg-emerald-50", category: "auth" },
  "auth.login_failed":           { label: "Sign-in failed",            icon: "login",  iconColor: "#ef4444", bgColor: "bg-red-50",     category: "auth" },
  "auth.logout":                 { label: "Signed out",                icon: "logout", iconColor: "#6b7280", bgColor: "bg-gray-100",   category: "auth" },
  "auth.oauth_login":            { label: "OAuth sign-in",             icon: "login",  iconColor: "#8b5cf6", bgColor: "bg-violet-50",  category: "auth" },
  "account.email_verified":      { label: "Email verified",            icon: "user",   iconColor: "#10b981", bgColor: "bg-emerald-50", category: "account" },
  "account.password_changed":    { label: "Password changed",          icon: "shield", iconColor: "#f59e0b", bgColor: "bg-amber-50",   category: "account" },
  "account.verification_resent": { label: "Verification email resent", icon: "user",   iconColor: "#6b7280", bgColor: "bg-gray-100",   category: "account" },
  "billing.subscription_activated":   { label: "Pro subscription activated", icon: "check",   iconColor: "#10b981", bgColor: "bg-emerald-50", category: "billing" },
  "billing.checkout_initiated":       { label: "Checkout started",           icon: "key",     iconColor: "#3b82f6", bgColor: "bg-blue-50",    category: "billing" },
  "billing.subscription_updated":     { label: "Subscription updated",       icon: "refresh", iconColor: "#8b5cf6", bgColor: "bg-violet-50",  category: "billing" },
  "billing.subscription_canceled":    { label: "Subscription canceled",      icon: "shield",  iconColor: "#ef4444", bgColor: "bg-red-50",     category: "billing" },
  "billing.plan_changed":             { label: "Plan changed",               icon: "refresh", iconColor: "#f59e0b", bgColor: "bg-amber-50",   category: "billing" },
  "billing.checkout_canceled":        { label: "Checkout canceled",          icon: "shield",  iconColor: "#6b7280", bgColor: "bg-gray-100",   category: "billing" },
  "billing.subscription_reactivated": { label: "Subscription reactivated",   icon: "check",   iconColor: "#10b981", bgColor: "bg-emerald-50", category: "billing" },
  "billing.sales_inquiry":            { label: "Sales inquiry submitted",    icon: "user",    iconColor: "#8b5cf6", bgColor: "bg-violet-50",  category: "billing" },
};

function AuditRow({ entry }: { entry: AuditLogEntry }) {
  const [expanded, setExpanded] = useState(false);
  const cfg = EVENT_CONFIG[entry.event] ?? { label: entry.event, icon: "shield" as const, iconColor: "#6b7280", bgColor: "bg-gray-100", category: "account" as const };
  const hasDetails = entry.ip || entry.user_agent || (entry.metadata && Object.keys(entry.metadata).length > 0);
  return (
    <div className={`border rounded-2xl transition-all duration-200 ${expanded ? "border-gray-200 shadow-sm" : "border-gray-100 hover:border-gray-200"} bg-white`}>
      <button onClick={() => hasDetails && setExpanded((v) => !v)}
        className={`w-full flex items-center gap-4 px-5 py-4 text-left ${hasDetails ? "cursor-pointer" : "cursor-default"}`}>
        <div className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${cfg.bgColor}`}><Icon d={icons[cfg.icon]} size={14} stroke={cfg.iconColor} /></div>
        <div className="flex-1 min-w-0">
          <p className="text-sm font-medium text-gray-900">{cfg.label}</p>
          <p className="text-xs text-gray-400 mono mt-0.5">{formatDate(entry.created_at)}</p>
        </div>
        <span className="text-xs text-gray-300 mono shrink-0 hidden sm:block">{formatRelative(entry.created_at)}</span>
        {hasDetails && <Icon d={icons.chevronDown} size={14} stroke="#d1d5db" className={`shrink-0 transition-transform duration-200 ${expanded ? "rotate-180" : ""}`} />}
      </button>
      {expanded && hasDetails && (
        <div className="border-t border-gray-100 px-5 py-4 bg-gray-50/50 rounded-b-2xl space-y-2">
          {entry.ip && (<div className="flex items-center gap-3 text-xs mono"><span className="text-gray-400 w-24 shrink-0">IP address</span><span className="text-gray-700">{entry.ip}</span></div>)}
          {entry.user_agent && (<div className="flex items-start gap-3 text-xs mono"><span className="text-gray-400 w-24 shrink-0">User agent</span><span className="text-gray-500 break-all leading-relaxed">{entry.user_agent}</span></div>)}
          {entry.metadata && Object.entries(entry.metadata).map(([k, v]) => (<div key={k} className="flex items-center gap-3 text-xs mono"><span className="text-gray-400 w-24 shrink-0">{k}</span><span className="text-gray-700">{v}</span></div>))}
        </div>
      )}
    </div>
  );
}

const CATEGORY_FILTERS: { id: AuditCategory; label: string }[] = [
  { id: "all", label: "All" }, { id: "pat", label: "Tokens" }, { id: "auth", label: "Auth" }, { id: "account", label: "Account" }, { id: "billing", label: "Billing" },
];

function AuditLogPage() {
  const [entries, setEntries] = useState<AuditLogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [category, setCategory] = useState<AuditCategory>("all");
  const [hasMore, setHasMore] = useState(false);
  const [total, setTotal] = useState(0);
  const pageRef = useRef(1);
  const SIZE = 20;

  const fetchEntries = useCallback(async (reset = false, cat = category) => {
    setLoading(true); setError(null);
    const targetPage = reset ? 1 : pageRef.current;
    try {
      const params = new URLSearchParams({ page: String(targetPage), size: String(SIZE), ...(cat !== "all" ? { category: cat } : {}) });
      const res = await fetch(`/api/audit-log?${params}`, { credentials: "include" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: AuditLogPage = await res.json();
      setEntries((prev) => reset ? data.items : [...prev, ...data.items]);
      setTotal(data.total); setHasMore(data.items.length === SIZE);
      pageRef.current = targetPage + 1;
    } catch { setError("Failed to load audit log. Please try again."); } finally { setLoading(false); }
  }, [category]);

  useEffect(() => { pageRef.current = 1; fetchEntries(true, category); }, [category]);

  return (
    <div className="max-w-3xl mx-auto py-10 px-8">
      <div className="mb-8">
        <h1 className="text-2xl font-semibold tracking-tight text-gray-950 mb-1">Audit Log</h1>
        <p className="text-sm text-gray-400 font-light leading-relaxed max-w-md">A complete record of security-relevant events on your account — token changes, sign-ins, billing, and account updates.</p>
      </div>
      {!loading && !error && (<div className="flex items-center gap-2 mb-5"><Icon d={icons.clock} size={13} stroke="#9ca3af" /><span className="text-xs text-gray-400 mono">{total} events recorded</span></div>)}
      <div className="flex items-center gap-1 mb-6 bg-gray-50 rounded-xl p-1 w-fit border border-gray-100">
        {CATEGORY_FILTERS.map((f) => (
          <button key={f.id} onClick={() => setCategory(f.id)}
            className={`text-xs px-3 py-1.5 rounded-lg mono transition-all duration-150 cursor-pointer ${category === f.id ? "bg-white text-gray-900 shadow-sm font-medium border border-gray-200" : "text-gray-400 hover:text-gray-600"}`}>
            {f.label}
          </button>
        ))}
      </div>
      {loading && entries.length === 0 && <Spinner />}
      {!loading && error && (
        <div className="flex items-center justify-between bg-red-50 border border-red-100 rounded-xl px-5 py-4">
          <div className="flex items-center gap-2"><Icon d={icons.alertCircle} size={15} stroke="#ef4444" /><p className="text-sm text-red-600">{error}</p></div>
          <button onClick={() => fetchEntries(true, category)} className="flex items-center gap-1.5 text-xs text-red-500 hover:text-red-700 mono cursor-pointer"><Icon d={icons.refresh} size={13} />Retry</button>
        </div>
      )}
      {!loading && !error && entries.length === 0 && (
        <div className="text-center py-16">
          <div className="w-12 h-12 rounded-2xl bg-gray-100 flex items-center justify-center mx-auto mb-3"><Icon d={icons.shield} size={20} stroke="#d1d5db" /></div>
          <p className="text-sm font-medium text-gray-300 mono">No events yet</p>
        </div>
      )}
      <div className="space-y-2">{entries.map((entry) => <AuditRow key={entry.id} entry={entry} />)}</div>
      {hasMore && !loading && (<button onClick={() => fetchEntries(false)} className="w-full mt-4 text-sm text-gray-500 hover:text-gray-700 cursor-pointer transition-colors mono flex items-center justify-center gap-1.5">Load more</button>)}
      {loading && entries.length > 0 && (<div className="flex justify-center mt-4"><svg className="w-4 h-4 animate-spin text-gray-400" viewBox="0 0 24 24" fill="none"><circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" /><path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" /></svg></div>)}
    </div>
  );
}

// ── Overview page ─────────────────────────────────────────────────────────────

function OverviewPage() {
  const [stats, setStats] = useState<APIRequestStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchAll = async () => {
      setLoading(true); setError(null);
      try {
        const [statsRes] = await Promise.all([
          fetch("/api/requests/stats", { credentials: "include" }),
        ]);
        if (!statsRes.ok) throw new Error("Failed to fetch");
        const statsData: APIRequestStats = await statsRes.json();
        setStats(statsData);
      } catch { setError("Failed to load overview data."); } finally { setLoading(false); }
    };
    fetchAll();
  }, []);

  if (loading) return <Spinner />;
  if (error || !stats) return (
    <div className="max-w-4xl mx-auto py-10 px-8">
      <h1 className="text-2xl font-semibold tracking-tight text-gray-950 mb-8">Overview</h1>
      <div className="flex items-center gap-2 bg-red-50 border border-red-100 rounded-xl px-5 py-4">
        <Icon d={icons.alertCircle} size={15} stroke="#ef4444" />
        <p className="text-sm text-red-600">{error ?? "No data available."}</p>
      </div>
    </div>
  );

  const usedPct = stats.daily_limit > 0 ? Math.round((stats.requests_today / stats.daily_limit) * 100) : 0;
  const statCards = [
    { label: "Requests today",    value: stats.requests_today.toLocaleString(),                                     sub: `${(stats.daily_limit - stats.requests_today).toLocaleString()} remaining` },
    { label: "Requests this month", value: stats.requests_this_month.toLocaleString(),                              sub: "calendar month" },
    { label: "Avg latency",       value: stats.avg_latency_ms != null ? `${stats.avg_latency_ms} ms` : "—",        sub: `last ${stats.latency_count} requests`, subGreen: true },
  ];

  return (
    <div className="max-w-4xl mx-auto py-10 px-8">
      <h1 className="text-2xl font-semibold tracking-tight text-gray-950 mb-8">Overview</h1>

      <div className="grid grid-cols-2 lg:grid-cols-3 gap-3 mb-6">
        {statCards.map(({ label, value, sub, subGreen }) => (
          <div key={label} className="border border-gray-100 rounded-2xl p-5 bg-white">
            <p className="text-xs text-gray-400 mono mb-2">{label}</p>
            <p className="text-2xl font-semibold tracking-tight text-gray-950 mb-1">{value}</p>
            <p className={`text-xs mono ${subGreen ? "text-emerald-500" : "text-gray-400"}`}>{sub}</p>
          </div>
        ))}
      </div>

      <div className="border border-gray-100 rounded-2xl p-5 bg-white mb-6">
        <div className="flex items-center justify-between mb-3">
          <div>
            <p className="text-xs text-gray-400 mono mb-0.5">Daily limit — Free plan</p>
            <p className="text-sm font-medium text-gray-950">
              {stats.requests_today.toLocaleString()} <span className="text-gray-300 font-normal">/ {stats.daily_limit.toLocaleString()} requests</span>
            </p>
          </div>
          <span className="text-xs mono text-gray-400">{usedPct}%</span>
        </div>
        <div className="h-2 bg-gray-100 rounded-full overflow-hidden">
          <div className="h-full rounded-full bg-gray-900 transition-all duration-500" style={{ width: `${usedPct}%` }} />
        </div>
        <p className="text-xs text-gray-400 mono mt-2">Resets at midnight UTC</p>
      </div>
    </div>
  );
}

// ── Billing page ──────────────────────────────────────────────────────────────

interface BillingStatusBannerProps {
  status: BillingStatus;
  activated: boolean;
}

function BillingStatusBanner({ status, activated }: BillingStatusBannerProps) {
  const [show, setShow] = useState(true);

  useEffect(() => {
    if (!status || !show) return;
    const timer = setTimeout(() => setShow(false), 8000);
    return () => clearTimeout(timer);
  }, [status, show]);

  if (!show || !status) return null;

  const isSuccess = status === "success";
  const confirmed = isSuccess && activated;
  return (
    <div className={`mb-6 rounded-2xl p-5 border flex items-start gap-3 ${
      confirmed
        ? "border-emerald-100 bg-emerald-50"
        : "border-gray-200 bg-gray-50"
    }`}>
      <div className={`w-8 h-8 rounded-lg flex items-center justify-center shrink-0 ${
        confirmed ? "bg-emerald-100" : "bg-gray-100"
      }`}>
        <Icon d={confirmed ? icons.check : icons.shield} size={16} stroke={confirmed ? "#10b981" : "#6b7280"} />
      </div>
      <div className="flex-1">
        <p className={`text-sm font-medium ${confirmed ? "text-emerald-900" : "text-gray-900"}`}>
          {isSuccess ? (confirmed ? "Welcome to Pro!" : "Finalizing your Pro subscription") : "Plan updated to Free"}
        </p>
        <p className={`text-xs mt-1 ${confirmed ? "text-emerald-700" : "text-gray-600"}`}>
          {isSuccess
            ? confirmed
              ? "Your Pro subscription is now active. Enjoy increased API quota and additional features."
              : "Payment received. We're confirming your subscription — refresh in a moment if this page hasn't updated."
            : "Your subscription has been cancelled. You're now on the Free plan."}
        </p>
      </div>
      <button
        onClick={() => setShow(false)}
        className="text-gray-400 hover:text-gray-600 transition-colors mt-0.5 cursor-pointer"
      >
        <Icon d={icons.close} size={16} />
      </button>
    </div>
  );
}

interface PendingCheckoutBannerProps {
  pending: PendingCheckout | null;
  onCheckoutComplete: () => void;
}

function PendingCheckoutBanner({ pending, onCheckoutComplete }: PendingCheckoutBannerProps) {
  const [loading, setLoading] = useState(false);

  if (!pending) return null;

  const handleContinueCheckout = async () => {
    setLoading(true);
    try {
      const res = await fetch("/api/billing/checkout", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (!res.ok) return;
      const data = (await res.json()) as { checkout_url: string };
      window.location.href = data.checkout_url;
    } finally {
      setLoading(false);
    }
  };

  const handleCancel = async () => {
    setLoading(true);
    try {
      const res = await fetch("/api/billing/checkout", {
        method: "DELETE",
        credentials: "include",
      });
      if (res.ok) onCheckoutComplete();
    } catch {}
    finally { setLoading(false); }
  };

  return (
    <div className="mb-6 rounded-2xl border border-amber-100 bg-amber-50 p-5">
      <div className="flex items-start gap-3">
        <Icon d={icons.alertCircle} size={16} stroke="#d97706" className="mt-0.5 shrink-0" />
        <div className="flex-1">
          <p className="text-sm font-medium text-amber-900">Incomplete checkout</p>
          <p className="text-xs text-amber-700 mt-1">You have an active checkout session. Continue where you left off or cancel.</p>
        </div>
      </div>
      <div className="flex gap-2 mt-4">
        <button
          onClick={handleContinueCheckout}
          disabled={loading}
          className="flex-1 text-xs px-3 py-2 rounded-lg bg-amber-600 text-white hover:bg-amber-700 font-medium transition-colors disabled:opacity-50 cursor-pointer"
        >
          Continue Checkout
        </button>
        <button
          onClick={handleCancel}
          disabled={loading}
          className="flex-1 text-xs px-3 py-2 rounded-lg border border-amber-200 text-amber-700 hover:bg-amber-100 font-medium transition-colors disabled:opacity-50 cursor-pointer"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

interface CurrentPlanCardProps {
  subscription: SubscriptionDetail | null;
  onReactivate: () => void;
  reactivateLoading: boolean;
}

function CurrentPlanCard({ subscription, onReactivate, reactivateLoading }: CurrentPlanCardProps) {
  if (!subscription) return null;

  const isActive = subscription.status === "active" || subscription.status === "trialing";
  const isScheduledCancel = subscription.cancel_at_period_end;
  const statusPill = isScheduledCancel
    ? "Cancelling"
    : isActive
    ? subscription.status === "trialing"
      ? "Trialing"
      : "Active"
    : subscription.status || "Free";

  const statusColor =
    isScheduledCancel ? "bg-gray-100 text-gray-700" : isActive ? "bg-emerald-50 text-emerald-700" : "bg-gray-100 text-gray-700";

  return (
    <div className="rounded-2xl border border-gray-100 bg-white p-6 mb-6">
      <div className="flex items-start justify-between mb-4">
        <div>
          <h3 className="text-sm font-semibold text-gray-900 mb-2">Current Plan</h3>
          <div className="flex items-center gap-2">
            <span className="text-2xl font-semibold text-gray-950">{subscription.effective_plan.display_name}</span>
            <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium mono ${statusColor}`}>
              {statusPill}
            </span>
          </div>
        </div>
      </div>

      {isActive && subscription.current_period_start && subscription.current_period_end && (
        <div className="mb-4 text-xs text-gray-500 mono">
          Billing period: {new Date(subscription.current_period_start).toLocaleDateString()} —{" "}
          {new Date(subscription.current_period_end).toLocaleDateString()}
        </div>
      )}

      {isScheduledCancel && subscription.scheduled_cancellation_date && (
        <div className="mb-4 p-3 rounded-lg bg-gray-50 border border-gray-100">
          <p className="text-xs text-gray-600">
            <span className="font-medium">Scheduled cancellation:</span> {new Date(subscription.scheduled_cancellation_date).toLocaleDateString()}
          </p>
          <p className="text-xs text-gray-500 mt-1">Your plan will end at the end of this billing period.</p>
        </div>
      )}

      {isScheduledCancel && (
        <button
          onClick={onReactivate}
          disabled={reactivateLoading}
          className="text-xs px-4 py-2 rounded-lg border border-gray-300 text-gray-700 hover:bg-gray-50 font-medium transition-colors disabled:opacity-50 cursor-pointer"
        >
          {reactivateLoading ? "Reactivating…" : "Reactivate subscription"}
        </button>
      )}
    </div>
  );
}

interface UsageCardProps {
  stats: APIRequestStats | null;
  subscription: SubscriptionDetail | null;
}

function UsageCard({ stats, subscription }: UsageCardProps) {
  if (!stats || !subscription?.effective_plan.api_quota) return null;

  const quota = subscription.effective_plan.api_quota;
  const used = stats.requests_this_month;
  const remaining = Math.max(0, quota - used);
  const usedPct = quota > 0 ? Math.round((used / quota) * 100) : 0;

  return (
    <div className="rounded-2xl border border-gray-100 bg-white p-6 mb-6">
      <div className="flex items-center justify-between mb-4">
        <h3 className="text-sm font-semibold text-gray-900">API Requests This Month</h3>
        <span className="text-xs mono text-gray-400">{usedPct}%</span>
      </div>
      <div className="mb-3">
        <p className="text-2xl font-semibold text-gray-950 mb-1">
          {used.toLocaleString()} <span className="text-gray-400 text-base font-normal">/ {quota.toLocaleString()}</span>
        </p>
        <p className="text-xs text-gray-500">{remaining.toLocaleString()} requests remaining</p>
      </div>
      <div className="h-2 bg-gray-100 rounded-full overflow-hidden">
        <div className="h-full bg-gray-900 rounded-full transition-all duration-500" style={{ width: `${usedPct}%` }} />
      </div>
      <p className="text-xs text-gray-400 mono mt-2">Resets on the first day of next month</p>
    </div>
  );
}

interface UpgradeCardProps {
  subscription: SubscriptionDetail | null;
  onUpgradeClick: () => void;
  upgradeLoading: boolean;
}

function UpgradeCard({ subscription, onUpgradeClick, upgradeLoading }: UpgradeCardProps) {
  const navigate = useNavigate();

  if (!subscription) return null;

  const planName = subscription.effective_plan.name;
  const isFree = planName === "free";
  const isPro = planName === "pro";

  if (!isFree && !isPro) return null;

  return (
    <div className="rounded-2xl border border-gray-100 bg-white p-6">
      <h3 className="text-sm font-semibold text-gray-900 mb-4">Upgrade</h3>
      {isFree && (
        <div>
          <p className="text-sm text-gray-600 mb-4">Get 10,000 requests/month and advanced features with our Pro plan.</p>
          <button
            onClick={onUpgradeClick}
            disabled={upgradeLoading}
            className="w-full text-sm px-4 py-2.5 rounded-lg bg-gray-950 text-white hover:bg-gray-800 font-medium transition-colors disabled:opacity-50 cursor-pointer"
          >
            {upgradeLoading ? "Preparing checkout…" : "Upgrade to Pro Plan"}
          </button>
        </div>
      )}
      {isPro && (
        <div>
          <p className="text-sm text-gray-600 mb-4">Need unlimited requests or dedicated support? Let's talk.</p>
          <button
            onClick={() => navigate("/contact-sales")}
            className="w-full text-sm px-4 py-2.5 rounded-lg border border-gray-300 text-gray-700 hover:bg-gray-50 font-medium transition-colors cursor-pointer"
          >
            Upgrade to Enterprise Plan
          </button>
        </div>
      )}
    </div>
  );
}

interface CancelSubscriptionButtonProps {
  subscription: SubscriptionDetail | null;
  onCancel: () => void;
  cancelLoading: boolean;
}

function CancelSubscriptionButton({ subscription, onCancel, cancelLoading }: CancelSubscriptionButtonProps) {
  if (
    !subscription ||
    subscription.status !== "active" ||
    subscription.cancel_at_period_end
  ) {
    return null;
  }

  return (
    <button
      onClick={onCancel}
      disabled={cancelLoading}
      className="text-xs px-4 py-2 rounded-lg border border-red-200 text-red-600 hover:bg-red-50 font-medium transition-colors disabled:opacity-50 cursor-pointer"
    >
      {cancelLoading ? "Cancelling…" : "Cancel subscription"}
    </button>
  );
}

function BillingPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const billingStatus: BillingStatus = (searchParams.get("billing_status") as BillingStatus) || null;
  
  const [subscription, setSubscription] = useState<SubscriptionDetail | null>(null);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [stats, setStats] = useState<APIRequestStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reactivateLoading, setReactivateLoading] = useState(false);
  const [cancelLoading, setCancelLoading] = useState(false);
  const [upgradeLoading, setUpgradeLoading] = useState(false);

  useEffect(() => {
    const fetchAll = async () => {
      setLoading(true);
      setError(null);
      try {
        const [subRes, plansRes, statsRes] = await Promise.all([
          fetch("/api/billing/subscription", { credentials: "include" }),
          fetch("/api/billing/plans", { credentials: "include" }),
          fetch("/api/requests/stats", { credentials: "include" }),
        ]);

        if (!subRes.ok || !plansRes.ok || !statsRes.ok) {
          throw new Error("Failed to fetch billing data");
        }

        const [subData, plansData, statsData] = await Promise.all([
          subRes.json() as Promise<SubscriptionDetail>,
          plansRes.json() as Promise<Plan[]>,
          statsRes.json() as Promise<APIRequestStats>,
        ]);

        setSubscription(subData);
        setPlans(plansData);
        setStats(statsData);
      } catch (err) {
        setError("Failed to load billing information. Please try again.");
        console.error(err);
      } finally {
        setLoading(false);
      }
    };

    fetchAll();
  }, []);

  const handleCheckoutComplete = () => {
    setSubscription((prev) =>
      prev ? { ...prev, pending_checkout: null } : null
    );
  };

  const handleUpgrade = async () => {
    setUpgradeLoading(true);
    try {
      const res = await fetch("/api/billing/checkout", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });

      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        setError(data.detail || "Failed to initiate checkout");
        setUpgradeLoading(false);
        return;
      }

      const data = await res.json() as { checkout_url: string };
      window.location.href = data.checkout_url;
    } catch (err) {
      setError("Failed to initiate checkout. Please try again.");
      console.error(err);
      setUpgradeLoading(false);
    }
  };

  const handleReactivate = async () => {
    setReactivateLoading(true);
    try {
      const res = await fetch("/api/billing/reactivate", {
        method: "POST",
        credentials: "include",
      });

      if (res.ok) {
        setSubscription((prev) =>
          prev
            ? {
                ...prev,
                cancel_at_period_end: false,
                scheduled_cancellation_date: null,
              }
            : null
        );
      } else {
        setError("Failed to reactivate subscription. Please try again.");
      }
    } catch {
      setError("Failed to reactivate subscription. Please try again.");
    } finally {
      setReactivateLoading(false);
    }
  };

  const handleCancel = async () => {
    if (!confirm("Are you sure? Your plan will end at the end of this billing period.")) return;

    setCancelLoading(true);
    try {
      const res = await fetch("/api/billing/cancel", {
        method: "POST",
        credentials: "include",
      });

      if (res.ok) {
        const data = await res.json() as { scheduled_cancellation_date: string };
        setSubscription((prev) =>
          prev
            ? {
                ...prev,
                cancel_at_period_end: true,
                scheduled_cancellation_date: data.scheduled_cancellation_date,
              }
            : null
        );
      } else {
        setError("Failed to cancel subscription. Please try again.");
      }
    } catch {
      setError("Failed to cancel subscription. Please try again.");
    } finally {
      setCancelLoading(false);
    }
  };

  if (loading) {
    return <Spinner />;
  }

  return (
    <div className="max-w-4xl mx-auto py-10 px-8">
      <div className="mb-8">
        <h1 className="text-2xl font-semibold tracking-tight text-gray-950 mb-2">Billing</h1>
        <p className="text-sm text-gray-400 font-light leading-relaxed">
          Manage your subscription, upgrade your plan, and track your API usage.
        </p>
      </div>

      {error && (
        <div className="mb-6 flex items-center gap-3 rounded-2xl border border-red-100 bg-red-50 p-4">
          <Icon d={icons.alertCircle} size={16} stroke="#ef4444" className="shrink-0" />
          <p className="text-xs text-red-600">{error}</p>
        </div>
      )}

      <BillingStatusBanner
        status={billingStatus}
        activated={subscription?.effective_plan.name === "pro" && (subscription.status === "active" || subscription.status === "trialing")}
      />
      <PendingCheckoutBanner pending={subscription?.pending_checkout || null} onCheckoutComplete={handleCheckoutComplete} />
      
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-6">
        <div className="lg:col-span-2">
          <CurrentPlanCard 
            subscription={subscription} 
            onReactivate={handleReactivate} 
            reactivateLoading={reactivateLoading}
          />
          <UsageCard stats={stats} subscription={subscription} />
        </div>
        <div>
          <UpgradeCard 
            subscription={subscription} 
            onUpgradeClick={handleUpgrade} 
            upgradeLoading={upgradeLoading}
          />
          {subscription?.status === "active" && !subscription.cancel_at_period_end && (
            <div className="mt-6 rounded-2xl border border-gray-100 bg-white p-6">
              <p className="text-xs text-gray-500 mb-4">Want to cancel your subscription?</p>
              <CancelSubscriptionButton 
                subscription={subscription} 
                onCancel={handleCancel} 
                cancelLoading={cancelLoading}
              />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ── Placeholder ───────────────────────────────────────────────────────────────

interface PlaceholderPageProps { name: string | undefined; }
function PlaceholderPage({ name }: PlaceholderPageProps) {
  return (
    <div className="flex items-center justify-center h-full text-gray-300">
      <div className="text-center">
        <p className="text-4xl font-semibold tracking-tight mb-2 text-gray-100">{name}</p>
        <p className="text-sm mono">Coming soon</p>
      </div>
    </div>
  );
}

// ── App ───────────────────────────────────────────────────────────────────────

export default function Dashboard() {
  const [searchParams] = useSearchParams();
  const initialActive: NavId =
    searchParams.get("tab") === "billing" || searchParams.get("billing_status")
      ? "billing"
      : "overview";
  const [active, setActive] = useState<NavId>(initialActive);

  const content: Partial<Record<NavId, ReactNode>> = {
    overview:  <OverviewPage />,
    tokens:    <TokensPage />,
    "audit-log": <AuditLogPage />,
    billing:   <BillingPage />,
  };

  const activeNav = NAV.find((n) => n.id === active);

  return (
    <>
      <style>{`
        @keyframes modalIn { from { opacity: 0; transform: scale(0.96) translateY(8px); } to { opacity: 1; transform: scale(1) translateY(0); } }
        .animate-modal { animation: modalIn 0.18s cubic-bezier(0.16,1,0.3,1) both; }
        * { box-sizing: border-box; }
      `}</style>
      <div className="flex h-screen bg-white overflow-hidden font-sans">
        <Sidebar active={active} setActive={setActive} />
        <div className="flex-1 flex flex-col min-w-0">
          <header className="flex items-center justify-between px-8 py-4 border-b border-gray-100 bg-white shrink-0">
            <div className="flex items-center gap-2 text-sm">
              <span className="text-gray-400 mono">volta.io</span>
              <Icon d={icons.chevron} size={13} stroke="#d1d5db" />
              <span className="text-gray-700 font-medium mono capitalize">{active}</span>
            </div>
            <div className="flex items-center gap-3">
              <div className="w-2 h-2 rounded-full bg-emerald-400" />
              <span className="text-xs text-gray-400 mono">All systems operational</span>
            </div>
          </header>
          <main className="flex-1 overflow-y-auto bg-white">
            {content[active] ?? <PlaceholderPage name={activeNav?.label} />}
          </main>
        </div>
      </div>
    </>
  );
}