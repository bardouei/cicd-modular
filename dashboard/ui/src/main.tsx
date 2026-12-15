import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { QRCodeSVG } from "qrcode.react";
import {
  Activity,
  ArrowLeft,
  ArrowUpLeft,
  Bot,
  Boxes,
  Building2,
  Check,
  ChevronLeft,
  CircleCheck,
  CircleX,
  Clock3,
  CodeXml,
  Copy,
  Cpu,
  Database,
  Eye,
  EyeOff,
  GitBranch,
  GitCommitHorizontal,
  Globe2,
  GraduationCap,
  History,
  LayoutDashboard,
  LoaderCircle,
  LockKeyhole,
  LogOut,
  Menu,
  MonitorCog,
  RefreshCw,
  RotateCcw,
  Search,
  Server,
  ShieldCheck,
  Terminal,
  UserRound,
  X,
} from "lucide-react";
import "@fontsource-variable/vazirmatn";
import "./style.css";

type Run = {
  id: string;
  commit: string;
  mode: string;
  status: string;
  started_at: string;
  finished_at?: string;
};
type Project = {
  project: string;
  repo: string;
  title: string;
  branch: string;
  icon: string;
  color: string;
  canPublish: boolean;
  checkOnly: boolean;
  external?: boolean;
  held?: boolean;
  unavailable?: boolean;
  head: string;
  active: string;
  deployed: string;
  previous: string;
  canRevert: boolean;
  auto: boolean;
  pending: boolean;
  history: Run[];
  services: string[];
  job?: { status: string; time: number; action: string };
};
type Data = {
  projects: Project[];
  metrics: number[][];
  disk: number;
  audit: {
    at: number;
    action: string;
    project: string;
    target: string;
    result: string;
  }[];
};
const icons = new Map<string, typeof CodeXml>([
  ["web", Globe2],
  ["desktop", MonitorCog],
  ["bot", Bot],
  ["admin", ShieldCheck],
  ["office", Building2],
  ["school", GraduationCap],
  ["api", Server],
  ["database", Database],
  ["code", CodeXml],
]);
const colors = new Set(["blue", "violet", "teal", "pink", "orange", "indigo"]);
const tint = (p: Project) => (colors.has(p.color) ? p.color : "blue");
const host = location.host;
document.title = host + " · CI/CD Modular";
const labels: Record<string, string> = {
  passed: "موفق",
  failed: "ناموفق",
  running: "در حال اجرا",
  pending: "نیاز به بررسی",
  unknown: "بدون اجرا",
  unavailable: "خطای تنظیمات",
  run: "انتشار",
  watch: "انتشار خودکار",
  check: "بررسی",
  prepare: "آماده‌سازی",
  pack: "بسته‌بندی",
  login: "ورود مدیر",
  rollback: "بازگشت",
  accepted: "پذیرفته شد",
  rejected: "رد شد",
  ok: "موفق",
  migration: "تغییر دیتابیس نیاز به بررسی دارد",
  busy: "اجرای دیگری در جریان است",
  stale: "نسخه تغییر کرد، دوباره بررسی کنید",
  offline: "ارتباط با سرور برقرار نشد",
  used: "این دعوت قبلاً استفاده شده است",
  rate: "پنج دقیقه دیگر دوباره تلاش کنید",
  denied: "رمز یا کد ورود معتبر نیست. از کد جدید استفاده کنید.",
};
const fa = (n: number) =>
  n.toLocaleString("fa-IR", { maximumFractionDigits: 1 });
const time = (t: string | number) =>
  new Date(t).toLocaleString("fa-IR", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
const ago = (s: string) => {
  if (!s) return "—";
  const v = Math.max(0, Math.floor((Date.now() - Date.parse(s)) / 60000));
  return v > 1440
    ? time(s)
    : v > 59
      ? fa(Math.floor(v / 60)) + " ساعت پیش"
      : v
        ? fa(v) + " دقیقه پیش"
        : "همین حالا";
};
const stat = (p: Project) =>
  p.unavailable
    ? "unavailable"
    : p.pending
      ? "pending"
      : p.job?.status === "running"
        ? "running"
        : p.history[0]?.status || "unknown";
const digits = (value: string) =>
  value
    .replace(/[۰-۹]/g, (n) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(n)))
    .replace(/[٠-٩]/g, (n) => String("٠١٢٣٤٥٦٧٨٩".indexOf(n)));
const invite =
  new URLSearchParams(location.hash.slice(1)).get("activate") || "";
if (invite) history.replaceState(null, "", location.pathname);

async function api(url: string, body?: unknown) {
  const r = await fetch(
    "/api/" + url,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Panel": "1" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const value = await r.json();
  if (!r.ok)
    throw new Error(
      typeof value.detail === "string" ? value.detail : "offline",
    );
  return value;
}
function Mark({ p }: { p: Project }) {
  const Icon = icons.get(p.icon) ?? CodeXml;
  const color = tint(p);
  return (
    <span className={"icon " + color}>
      <Icon size={20} />
    </span>
  );
}
function State({ v }: { v: string }) {
  return (
    <span className={"badge " + v}>
      <i />
      {labels[v] || v}
    </span>
  );
}
function Commit({ hash }: { hash?: string }) {
  return (
    <code title={hash} dir="ltr">
      {hash?.slice(0, 8) || "—"}
    </code>
  );
}
function Brand() {
  return (
    <div className="brand" dir="ltr">
      <img src="/mark.svg" width="38" />
      <strong>
        CI/CD <span>Modular</span>
      </strong>
    </div>
  );
}

function Login({ ready }: { ready: () => void }) {
  const [uri, setUri] = useState(""),
    [error, setError] = useState(""),
    [show, setShow] = useState(false),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    if (invite)
      api("enroll", { invite })
        .then((r) => setUri(r.uri))
        .catch((e) =>
          setError(labels[e.message] || "لینک فعال‌سازی نامعتبر است"),
        );
  }, []);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const form = new FormData(e.currentTarget);
    try {
      await api("login", {
        invite,
        password: form.get("password"),
        code: digits(String(form.get("code"))),
      });
      ready();
    } catch (e) {
      setError(labels[(e as Error).message] || "خطا در ورود");
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="login">
      <form onSubmit={submit}>
        <Brand />
        <p dir="ltr">{host}</p>
        <h1>{uri ? "فعال‌سازی حساب مدیر" : "ورود به پنل انتشار"}</h1>
        <p>
          {uri
            ? "کد را با برنامهٔ رمزساز اسکن کنید و یک رمز حداقل ۱۲ کاراکتری انتخاب کنید."
            : "رمز عبور و کد شش‌رقمی برنامهٔ رمزساز را وارد کنید."}
        </p>
        {uri && (
          <div className="qr">
            <QRCodeSVG size={158} marginSize={3} value={uri} />
          </div>
        )}
        <label>
          {uri ? "رمز عبور جدید" : "رمز عبور"}
          <div className="field">
            <LockKeyhole />
            <input
              dir="ltr"
              name="password"
              autoComplete={uri ? "new-password" : "current-password"}
              required
              minLength={12}
              maxLength={128}
              type={show ? "text" : "password"}
            />
            <button
              type="button"
              onClick={() => setShow(!show)}
              aria-label="نمایش رمز"
            >
              {show ? <EyeOff /> : <Eye />}
            </button>
          </div>
        </label>
        <label>
          کد یک‌بارمصرف
          <div className="field">
            <ShieldCheck />
            <input
              dir="ltr"
              name="code"
              inputMode="numeric"
              autoComplete="one-time-code"
              minLength={6}
              maxLength={6}
              required
            />
          </div>
        </label>
        {error && <p role="alert">{error}</p>}
        <button disabled={busy} className="primary">
          {busy ? "در حال بررسی…" : uri ? "فعال‌سازی و ورود" : "ورود به پنل"}
          <ArrowLeft />
        </button>
      </form>
    </main>
  );
}

function Chart({ values, id }: { values: number[]; id: string }) {
  if (values.length < 2) return null;
  const max = Math.min(100, Math.max(...values) + 3),
    min = Math.max(0, Math.min(...values) - 3);
  const pts = values.map((y, i) => [
    (i * 120) / (values.length - 1),
    30 - (28 * (y - min)) / (max - min),
  ]);
  const line = "M" + pts.map((p) => p.join(",")).join(" L");
  return (
    <svg
      className="chart"
      viewBox="0 0 120 34"
      preserveAspectRatio="none"
      aria-hidden
    >
      <defs>
        <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
          <stop stopColor="currentColor" stopOpacity=".22" />
          <stop offset="1" stopColor="currentColor" stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={line + " L120 34 L0 34 Z"} fill={"url(#" + id + ")"} />
      <path
        d={line}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
function Summary({ data }: { data: Data }) {
  const metrics = data.metrics,
    rows = data.projects
      .flatMap((p) => p.history)
      .filter(
        (r) =>
          r.finished_at && Date.parse(r.finished_at) > Date.now() - 86400000,
      );
  const passed = rows.filter((r) => r.status === "passed").length;
  return (
    <div className="metrics">
      <article>
        <label>
          <Boxes /> پروژه‌های فعال
        </label>
        <div>
          <b>{fa(data.projects.filter((p) => p.active).length)}</b>
          <span>از {fa(data.projects.length)} پروژه</span>
        </div>
      </article>
      <article className="teal">
        <label>
          <CircleCheck />
          موفقیت در ۲۴ ساعت
        </label>
        <div>
          <b>{rows.length ? fa((100 * passed) / rows.length) + "٪" : "—"}</b>
          <span>{fa(rows.length)} اجرا</span>
        </div>
      </article>
      {[
        ["پردازنده", "blue", Cpu],
        ["حافظهٔ رم", "violet", Database],
      ].map(([name, color, Icon], i) => (
        <article key={String(color)} className={String(color)}>
          <label>
            <Icon />
            {String(name)}
          </label>
          <div>
            <b>{metrics.length ? fa(metrics.at(-1)![i + 1]) + "٪" : "—"}</b>
            <Chart values={metrics.map((r) => r[i + 1])} id={String(color)} />
          </div>
        </article>
      ))}
    </div>
  );
}

function LogView({ project, run }: { project: string; run: Run }) {
  const [text, setText] = useState("در حال دریافت لاگ…"),
    [copy, setCopy] = useState(false);
  const area = useRef<HTMLPreElement>(null),
    follow = useRef(true);
  useEffect(() => {
    const stream = new EventSource("/api/log/" + project + "/" + run.id);
    stream.onmessage = (e) => {
      setText(JSON.parse(e.data).text || "…");
      if (run.status !== "running") stream.close();
    };
    stream.addEventListener("unavailable", () => {
      setText("لاگ در دسترس نیست");
      stream.close();
    });
    stream.onerror = () => setText("در حال اتصال دوباره…");
    return () => stream.close();
  }, [project, run.id, run.status]);
  useEffect(() => {
    const el = area.current;
    if (el && follow.current) el.scrollTop = el.scrollHeight;
  }, [text]);
  return (
    <section className="log">
      <div className="row">
        <strong>
          <Terminal /> خروجی اجرا
        </strong>
        <button
          onClick={async () => {
            await navigator.clipboard.writeText(text);
            setCopy(true);
            setTimeout(() => setCopy(false), 1800);
          }}
        >
          {copy ? <Check /> : <Copy />} {copy ? "کپی شد" : "کپی"}
        </button>
      </div>
      <pre
        dir="ltr"
        ref={area}
        onScroll={(e) => {
          const el = e.currentTarget;
          follow.current =
            el.scrollHeight - el.scrollTop - el.clientHeight < 24;
        }}
      >
        {text}
      </pre>
    </section>
  );
}

function HistoryList({
  projects,
  choose,
  filter = "",
}: {
  projects: Project[];
  choose: (p: Project, r: Run) => void;
  filter?: string;
}) {
  const rows = projects
    .flatMap((p) => p.history.map((r) => ({ p, r })))
    .filter(({ r }) => !filter || r.status === filter)
    .sort((a, b) => b.r.started_at.localeCompare(a.r.started_at));
  return (
    <div>
      {!rows.length && <p className="empty">اجرایی ثبت نشده است.</p>}
      {rows.map(({ p, r }) => (
        <button
          key={p.project + r.id}
          className="item"
          onClick={() => choose(p, r)}
        >
          <span className={"run-icon " + r.status}>
            {r.status === "passed" ? (
              <CircleCheck />
            ) : r.status === "running" ? (
              <LoaderCircle className="spin" />
            ) : (
              <CircleX />
            )}
          </span>
          <span className="grow">
            <strong>
              {projects.length > 1 ? p.title : labels[r.mode] || r.mode}
            </strong>
            <small>
              {time(r.started_at)}{" "}
              {projects.length > 1 ? " · " + (labels[r.mode] || r.mode) : ""}
            </small>
          </span>
          <Commit hash={r.commit} />
          <span className="duration">
            {r.finished_at
              ? fa(
                  Math.max(
                    0,
                    Math.round(
                      (Date.parse(r.finished_at) - Date.parse(r.started_at)) /
                        1000,
                    ),
                  ),
                ) + " ثانیه"
              : "در حال اجرا"}
          </span>
          <ChevronLeft />
        </button>
      ))}
    </div>
  );
}

function App() {
  const [data, setData] = useState<Data>(),
    [login, setLogin] = useState(!!invite),
    [error, setError] = useState(""),
    [refreshing, spin] = useState(false);
  const [tab, setTab] = useState("overview"),
    [mobile, menu] = useState(false),
    [search, setSearch] = useState(""),
    [filter, setFilter] = useState("");
  const [project, select] = useState(""),
    [runId, pick] = useState(""),
    [confirm, setConfirm] = useState<{
      op: string;
      project: string;
      active: string;
      target: string;
    }>(),
    [sending, send] = useState(false),
    [notice, alertText] = useState("");
  const current = data?.projects.find((p) => p.project === project),
    selected = current?.history.find((r) => r.id === runId);
  const generation = useRef(0);
  async function load(manual = false) {
    const g = generation.current;
    if (manual) spin(true);
    try {
      const response = await api("summary");
      if (g === generation.current) {
        setData(response);
        setError("");
      }
    } catch (e) {
      if ((e as Error).message === "login") {
        generation.current++;
        setData(undefined);
        setLogin(true);
        close();
      } else setError(labels.offline);
    } finally {
      spin(false);
    }
  }
  useEffect(() => {
    if (!login) {
      load();
      const t = setInterval(() => {
        if (!document.hidden) load();
      }, 5000);
      return () => clearInterval(t);
    }
  }, [login]);
  function close() {
    select("");
    pick("");
    setConfirm(undefined);
    alertText("");
    menu(false);
  }
  function open(p: Project, r?: Run) {
    close();
    select(p.project);
    pick(r?.id || "");
  }
  function switchTo(t: string) {
    close();
    setTab(t);
    setFilter("");
    setSearch("");
  }
  useEffect(() => {
    function esc(e: KeyboardEvent) {
      if (e.key === "Escape" && !sending) {
        if (confirm) setConfirm(undefined);
        else close();
      }
    }
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [confirm, sending]);
  async function act() {
    send(true);
    try {
      await api("action", confirm);
      alertText("درخواست ثبت شد. نتیجه در وضعیت عملیات نمایش داده می‌شود.");
      pick("");
      await load();
    } catch (e) {
      alertText(labels[(e as Error).message] || "درخواست اجرا نشد");
    } finally {
      send(false);
      setConfirm(undefined);
    }
  }
  if (login)
    return (
      <Login
        ready={() => {
          if (invite) location.replace("/");
          else setLogin(false);
        }}
      />
    );
  if (!data)
    return (
      <main className="login">
        {error ? (
          <button className="primary" onClick={() => load()}>
            {error} · تلاش مجدد
          </button>
        ) : (
          <LoaderCircle className="spin" color="white" />
        )}
      </main>
    );
  const nav: [string, string, typeof Bot][] = [
    ["overview", "نمای کلی", LayoutDashboard],
    ["history", "تاریخچهٔ اجراها", History],
    ["audit", "فعالیت مدیر", Activity],
  ];
  const title = (id: string) =>
    data.projects.find((p) => p.project === id)?.title ?? id;
  const shown = data.projects.filter((p) =>
    (p.repo + p.title + p.project)
      .toLowerCase()
      .includes(search.trim().toLowerCase()),
  );
  const busy = data.projects.some((p) => stat(p) === "running");
  return (
    <div className="shell">
      {mobile && <div className="shade" onClick={() => menu(false)} />}
      <aside className={mobile ? "expand" : ""}>
        <Brand />
        <nav>
          {nav.map(([id, name, Icon]) => (
            <button
              key={id}
              className={tab === id ? "active" : ""}
              onClick={() => switchTo(id)}
            >
              <Icon />
              {name}
            </button>
          ))}
        </nav>
        <h4>پروژه‌ها</h4>
        <nav className="shortcuts">
          {data.projects.map((p) => (
            <button key={p.project} onClick={() => open(p)}>
              <i className={tint(p)} />
              {p.title}
              <ChevronLeft />
            </button>
          ))}
        </nav>
        <footer>
          <div className="row">
            <Server /> فضای دیسک <span>{fa(data.disk)}٪</span>
          </div>
          <div className="bar">
            <i style={{ width: data.disk + "%" }} />
          </div>
        </footer>
      </aside>
      <main className="page">
        <header>
          <button
            className="hamburger"
            onClick={() => menu(true)}
            aria-label="منو"
          >
            <Menu />
          </button>
          <span className="crumb">مدیریت انتشار</span>
          <ChevronLeft className="crumb" />
          <strong>{nav.find((n) => n[0] === tab)?.[1]}</strong>
          <div className="grow" />
          <span className={"live " + (error ? "down" : "")}>
            <i />
            {error ? "قطع ارتباط" : "متصل"}
          </span>
          <div className="user">
            <UserRound />
            مدیر
          </div>
          <button
            title="خروج"
            aria-label="خروج"
            onClick={async () => {
              await api("logout", {});
              location.replace("/");
            }}
          >
            <LogOut />
          </button>
        </header>
        <div className="content">
          <div className="row heading">
            <div>
              <h1>
                {tab === "overview"
                  ? "نمای کلی انتشارها"
                  : nav.find((n) => n[0] === tab)?.[1]}
              </h1>
              <p>
                {tab === "overview"
                  ? "وضعیت پروژه‌ها و منابع سرور · " + host
                  : tab === "history"
                    ? "تا ۶۰ اجرای اخیر هر پروژه به وقت دستگاه"
                    : "ورود به پنل و درخواست‌های انتشار و بازگشت"}
              </p>
            </div>
            <button className="soft" onClick={() => load(true)}>
              <RefreshCw className={refreshing ? "spin" : ""} />
              به‌روزرسانی
            </button>
          </div>
          {error && (
            <p role="alert">{error} · آخرین اطلاعات دریافتی را می‌بینید.</p>
          )}
          {tab === "overview" && <Summary data={data} />}
          <section className="panel">
            {tab !== "audit" && (
              <div className="row toolbar">
                <h2>{tab === "overview" ? "پروژه‌ها" : "همهٔ اجراها"}</h2>
                <div className="filter">
                  <div className="search">
                    <Search />
                    <input
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="جست‌وجوی پروژه…"
                      aria-label="جست‌وجوی پروژه"
                    />
                  </div>
                  <select
                    value={filter}
                    aria-label="فیلتر وضعیت"
                    onChange={(e) => setFilter(e.target.value)}
                  >
                    <option value="">همهٔ وضعیت‌ها</option>
                    {["passed", "running", "failed"].map((k) => (
                      <option key={k} value={k}>
                        {labels[k]}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            )}
            {tab === "overview" && (
              <>
                <div className="grid columns">
                  <span>پروژه / مخزن</span>
                  <span>آخرین اجرا</span>
                  <span>نسخهٔ فعال</span>
                  <span>زمان اجرا</span>
                  <span>انتشار خودکار</span>
                  <span />
                </div>
                {shown
                  .filter((p) => !filter || filter === stat(p))
                  .map((p) => (
                    <button
                      key={p.project}
                      className="grid project"
                      onClick={() => open(p)}
                    >
                      <div className="identity">
                        <Mark p={p} />
                        <div>
                          <strong>{p.title}</strong>
                          <small dir="ltr">{p.repo}</small>
                        </div>
                      </div>
                      <State v={stat(p)} />
                      <div className="hash">
                        <GitCommitHorizontal />
                        <Commit hash={p.active} />
                      </div>
                      <span
                        className="age"
                        title={
                          p.history.length ? time(p.history[0].started_at) : ""
                        }
                      >
                        {ago(p.history[0]?.started_at)}
                      </span>
                      <span className="auto">
                        <GitBranch />
                        {p.auto ? "فعال" : "غیرفعال"}
                      </span>
                      <ChevronLeft />
                    </button>
                  ))}
                {!shown.some((p) => !filter || filter === stat(p)) && (
                  <p className="empty">
                    {data.projects.length
                      ? "پروژه‌ای پیدا نشد."
                      : "هنوز پروژه‌ای ثبت نشده است. پروژهٔ اول را با دستور cicd-project روی سرور اضافه کنید."}
                  </p>
                )}
              </>
            )}
            {tab === "history" && (
              <HistoryList projects={shown} filter={filter} choose={open} />
            )}
            {tab === "audit" &&
              data.audit.map((a, i) => (
                <div key={i} className="item">
                  <Activity />
                  <div className="grow">
                    <strong>
                      {labels[a.action]} {title(a.project)}
                    </strong>
                    <small>{time(a.at * 1000)}</small>
                  </div>
                  <Commit hash={a.target} />
                  <span>{labels[a.result]}</span>
                </div>
              ))}
          </section>
          <div className="foot">
            <Clock3 />
            زمان‌ها به وقت دستگاه<span dir="ltr">{host}</span>
          </div>
        </div>
      </main>
      {current && (
        <div className="shade overlay" onClick={close}>
          <section
            className="drawer"
            role="dialog"
            aria-label={current.title}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="row">
              <div className="identity">
                <Mark p={current} />
                <div>
                  <h2>{current.title}</h2>
                  <small>{current.repo}</small>
                </div>
              </div>
              <button className="soft" aria-label="بستن" onClick={close}>
                <X />
              </button>
            </div>
            <div className="details">
              <div>
                نسخهٔ فعال
                <Commit hash={current.active} />
              </div>
              <div>
                آخرین نسخهٔ <bdi>{current.branch}</bdi>
                <Commit hash={current.head} />
              </div>
              <div>
                نسخهٔ قبلی
                <Commit hash={current.previous} />
              </div>
            </div>
            <div className="actions">
              {["run", "rollback"].map((op) => {
                const rev = op === "rollback",
                  target = rev ? current.previous : current.head;
                return (
                  <button
                    key={op}
                    className={rev ? "soft" : "primary"}
                    disabled={
                      busy ||
                      !!error ||
                      current.pending ||
                      !current.canPublish ||
                      (!!current.external && current.active === current.head) ||
                      !target ||
                      (rev && !current.canRevert)
                    }
                    onClick={() => {
                      alertText("");
                      setConfirm({
                        op,
                        target,
                        active: current.active,
                        project,
                      });
                    }}
                  >
                    {rev ? <RotateCcw /> : <ArrowUpLeft />}
                    {rev ? (
                      "بازگشت به قبل"
                    ) : (
                      <>
                        انتشار از <bdi>{current.branch}</bdi>
                      </>
                    )}
                  </button>
                );
              })}
            </div>
            {current.unavailable ? (
              <p role="alert">
                تنظیمات یا فایل‌های پروژه روی سرور را بررسی کنید.
              </p>
            ) : current.checkOnly ? (
              <p>این پروژه فقط برای اجرای تست‌ها تنظیم شده است.</p>
            ) : current.held ? (
              <p>شاخهٔ فعلی خارج از نسخهٔ مجاز انتشار این پروژه است.</p>
            ) : !current.canPublish ? (
              <p>دسترسی انتشار از پنل برای این پروژه فعال نیست.</p>
            ) : !current.head ? (
              <p>شاخهٔ تنظیم‌شده در مخزن محلی سرور پیدا نشد.</p>
            ) : current.external ? (
              <p>
                {current.active === current.head ? "آخرین نسخه فعال است. " : ""}
                انتشار از مسیر اختصاصی پروژه انجام می‌شود. بازگشت دستی از پنل در
                دسترس نیست.
              </p>
            ) : (
              !current.canRevert && <p>نسخهٔ سازگار برای بازگشت موجود نیست.</p>
            )}
            {current.pending && (
              <p role="alert">عملیات قبلی به بررسی سرور نیاز دارد.</p>
            )}
            {notice && <p>{notice}</p>}
            {current.job && (
              <p>
                آخرین درخواست پنل · {labels[current.job.action]} ·{" "}
                {labels[current.job.status]} · {time(current.job.time * 1000)}
              </p>
            )}
            {selected ? (
              <>
                <button className="link" onClick={() => pick("")}>
                  همهٔ اجراها <ChevronLeft />
                </button>
                <div className="row">
                  <Commit hash={selected.commit} />
                  <span>{time(selected.started_at)}</span>
                  <State v={selected.status} />
                </div>
                <LogView project={project} key={selected.id} run={selected} />
              </>
            ) : (
              <>
                <h3>تاریخچه و لاگ اجراها</h3>
                <HistoryList projects={[current]} choose={open} />
              </>
            )}
          </section>
        </div>
      )}
      {confirm && (
        <div className="shade confirm">
          <section role="alertdialog">
            <h2>
              تأیید {labels[confirm.op]} · {title(confirm.project)}
            </h2>
            <p>
              نسخهٔ فعال از <Commit hash={confirm.active} /> به{" "}
              <Commit hash={confirm.target} /> تغییر می‌کند.
            </p>
            <p>
              {confirm.op === "rollback"
                ? "بازگشت فقط سرویس را تغییر می‌دهد. داده‌های پایگاه داده به عقب برنمی‌گردند."
                : "این عملیات روی سرور " +
                  host +
                  " انجام می‌شود و ممکن است سرویس لحظه‌ای قطع شود."}
            </p>
            <div className="actions">
              <button className="primary" disabled={sending} onClick={act}>
                تأیید و اجرا
              </button>
              <button
                className="soft"
                disabled={sending}
                onClick={() => setConfirm(undefined)}
              >
                انصراف
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
