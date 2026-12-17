import { useCallback, useEffect, useState, type FormEvent } from "react";

import {
  adminListDocuments,
  createEmployee,
  errorMessage,
  getEmployee,
  getPermissions,
  listEmployees,
  setPermissions,
  updateEmployee,
} from "../../api/client";
import type { AdminDocument, Employee, EmployeeDetail, EmployeeList } from "../../api/types";
import { ConfirmDialog, Drawer, Modal } from "../../components/dialogs";
import { Badge, Banner, Button, Card, EmptyState, formatDate, INPUT_CLASS, Icon, PageTitle, SectionTitle, Spinner, TH, timeAgo } from "../../components/ui";
import { describeAccess, withEmployee } from "../../lib/access";

export function AdminEmployeesPage() {
  const [data, setData] = useState<EmployeeList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [department, setDepartment] = useState("");
  const [activity, setActivity] = useState("");
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setData(await listEmployees({ q: search.trim(), department, active: activity === "" ? undefined : activity === "active" }));
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, [search, department, activity]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 250);
    return () => window.clearTimeout(timer);
  }, [refresh]);

  const filtered = search.trim() !== "" || department !== "" || activity !== "";

  return (
    <div>
      <PageTitle title="Employees" subtitle="Create employee accounts, switch access on or off, and decide which documents each person can read." />
      {error && (
        <div className="mb-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}
      <Card className="overflow-x-auto">
        <div className="mb-4 flex flex-wrap gap-2">
          <label className="relative min-w-52 flex-1">
            <span className="sr-only">Search employees</span>
            <Icon name="search" className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
            <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search by name or email" className={`w-full pl-9 ${INPUT_CLASS}`} />
          </label>
          <label>
            <span className="sr-only">Department</span>
            <select value={department} onChange={(e) => setDepartment(e.target.value)} className={INPUT_CLASS}>
              <option value="">All departments</option>
              {data?.departments.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="sr-only">Account status</span>
            <select value={activity} onChange={(e) => setActivity(e.target.value)} className={INPUT_CLASS}>
              <option value="">Active and inactive</option>
              <option value="active">Active only</option>
              <option value="inactive">Inactive only</option>
            </select>
          </label>
          <Button onClick={() => setCreating(true)}>
            <Icon name="plus" />
            Add employee
          </Button>
        </div>

        {data === null && !error && <Spinner label="Loading..." />}
        {data?.items.length === 0 && (
          <EmptyState title={filtered ? "No employees match" : "No employees yet"} icon="users">
            {filtered ? "Try a different search or filter." : "Add an employee, or they can create their own account on the sign-in page."}
          </EmptyState>
        )}
        {data && data.items.length > 0 && (
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead>
              <tr>
                <th className={TH}>Employee</th>
                <th className={TH}>Department</th>
                <th className={TH}>Status</th>
                <th className={`${TH} text-right`}>Documents</th>
                <th className={`${TH} text-right`}>Questions</th>
                <th className={TH}>Last sign-in</th>
                <th />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {data.items.map((e) => (
                <tr key={e.id}>
                  <td className="py-2.5 pr-3">
                    <button type="button" onClick={() => setOpenId(e.id)} className="text-left font-medium text-ink hover:text-accent">
                      {e.name}
                    </button>
                    <p className="text-xs text-muted">{e.email}</p>
                  </td>
                  <td className="py-2.5 pr-3 text-ink-2">{e.department ?? "-"}</td>
                  <td className="py-2.5 pr-3">
                    <Badge kind={e.is_active ? "good" : "neutral"}>{e.is_active ? "active" : "inactive"}</Badge>
                  </td>
                  <td className="py-2.5 pr-4 text-right tabular-nums text-ink-2">{e.accessible_documents}</td>
                  <td className="py-2.5 pr-4 text-right tabular-nums text-ink-2">{e.questions_asked}</td>
                  <td className="whitespace-nowrap py-2.5 pr-3 text-xs text-muted">{e.last_login_at ? timeAgo(e.last_login_at) : "never"}</td>
                  <td className="py-2.5 text-right">
                    <Button variant="ghost" onClick={() => setOpenId(e.id)}>
                      Manage
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {creating && (
        <CreateEmployeeModal
          departments={data?.departments ?? []}
          onClose={() => setCreating(false)}
          onCreated={(employee) => {
            setCreating(false);
            void refresh();
            setOpenId(employee.id);
          }}
        />
      )}
      {openId && <EmployeeDrawer id={openId} onClose={() => setOpenId(null)} onChanged={() => void refresh()} />}
    </div>
  );
}

// ----------------------------------------------------------------------------- create
function CreateEmployeeModal({ departments, onClose, onCreated }: { departments: string[]; onClose: () => void; onCreated: (e: Employee) => void }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [department, setDepartment] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onCreated(await createEmployee({ name: name.trim(), email: email.trim(), password, department: department.trim() || null }));
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <Modal
      title="Add an employee"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" form="create-employee" disabled={busy}>
            {busy ? "Creating..." : "Create account"}
          </Button>
        </>
      }
    >
      <form id="create-employee" onSubmit={submit} className="space-y-3">
        {error && <Banner tone="error">{error}</Banner>}
        <label className="block text-sm font-medium text-ink-2">
          Full name
          <input required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} className={`mt-1 w-full ${INPUT_CLASS}`} />
        </label>
        <label className="block text-sm font-medium text-ink-2">
          Email
          <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} className={`mt-1 w-full ${INPUT_CLASS}`} />
        </label>
        <label className="block text-sm font-medium text-ink-2">
          Department <span className="font-normal text-muted">(optional)</span>
          <input list="departments" maxLength={60} value={department} onChange={(e) => setDepartment(e.target.value)} className={`mt-1 w-full ${INPUT_CLASS}`} />
          <datalist id="departments">
            {departments.map((d) => (
              <option key={d} value={d} />
            ))}
          </datalist>
        </label>
        <label className="block text-sm font-medium text-ink-2">
          First password
          <input type="password" required minLength={8} maxLength={128} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} className={`mt-1 w-full ${INPUT_CLASS}`} />
          <span className="mt-1 block text-xs font-normal text-muted">At least 8 characters. Tell the employee; they can change it under Profile.</span>
        </label>
        <p className="text-xs text-muted">The account is an employee account. It cannot see any document until you share one with it.</p>
      </form>
    </Modal>
  );
}

// ----------------------------------------------------------------------------- details
function EmployeeDrawer({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const [employee, setEmployee] = useState<EmployeeDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmOff, setConfirmOff] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    getEmployee(id)
      .then(setEmployee)
      .catch((err) => setError(errorMessage(err)));
  }, [id]);
  useEffect(load, [load]);

  const change = async (body: Parameters<typeof updateEmployee>[1], message: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await updateEmployee(id, body);
      setNotice(message);
      load();
      onChanged();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
      setConfirmOff(false);
    }
  };

  return (
    <Drawer
      title={employee?.name ?? "Employee"}
      subtitle={employee && <span>{employee.email}</span>}
      onClose={onClose}
    >
      {error && (
        <div className="mb-3">
          <Banner tone="error">{error}</Banner>
        </div>
      )}
      {notice && (
        <div className="mb-3">
          <Banner tone="success">{notice}</Banner>
        </div>
      )}
      {!employee && !error && <Spinner label="Loading..." />}
      {employee && (
        <div className="space-y-6">
          <section>
            <div className="mb-2 flex items-center justify-between">
              <Badge kind={employee.is_active ? "good" : "neutral"}>{employee.is_active ? "Active" : "Deactivated"}</Badge>
              {employee.is_active ? (
                <Button variant="danger" disabled={busy} onClick={() => setConfirmOff(true)}>
                  Deactivate
                </Button>
              ) : (
                <Button variant="secondary" disabled={busy} onClick={() => void change({ is_active: true }, "Account activated.")}>
                  Activate
                </Button>
              )}
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-sm">
              {(
                [
                  ["Department", employee.department ?? "Not set"],
                  ["Created", formatDate(employee.created_at)],
                  ["Last sign-in", employee.last_login_at ? formatDate(employee.last_login_at) : "Never"],
                  ["Questions asked", String(employee.questions_asked)],
                  ["Questions this week", String(employee.recent_questions)],
                  ["Documents they can read", String(employee.accessible_documents)],
                ] as [string, string][]
              ).map(([label, value]) => (
                <div key={label} className="contents">
                  <dt className="text-muted">{label}</dt>
                  <dd className="text-ink">{value}</dd>
                </div>
              ))}
            </dl>
          </section>

          <ProfileForm employee={employee} busy={busy} onSave={(body, message) => change(body, message)} />
          <AccessChecklist employee={employee} onChanged={() => { load(); onChanged(); }} />
        </div>
      )}
      {confirmOff && employee && (
        <ConfirmDialog
          title="Deactivate this account?"
          confirmLabel="Deactivate"
          busy={busy}
          onCancel={() => setConfirmOff(false)}
          onConfirm={() => void change({ is_active: false }, "Account deactivated. Their sessions were ended.")}
          message={
            <>
              <p>
                <strong>{employee.name}</strong> will be signed out immediately and will not be able to sign in again until you activate the account.
              </p>
              <p className="mt-2 text-muted">Their conversations and history are kept.</p>
            </>
          }
        />
      )}
    </Drawer>
  );
}

function ProfileForm({
  employee,
  busy,
  onSave,
}: {
  employee: EmployeeDetail;
  busy: boolean;
  onSave: (body: { name?: string; department?: string | null; new_password?: string }, message: string) => Promise<void>;
}) {
  const [name, setName] = useState(employee.name);
  const [department, setDepartment] = useState(employee.department ?? "");
  const [password, setPassword] = useState("");

  return (
    <section>
      <SectionTitle>Edit</SectionTitle>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void onSave({ name: name.trim(), department: department.trim() || null }, "Details saved.");
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-sm font-medium text-ink-2">
            Name
            <input required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} className={`mt-1 w-full ${INPUT_CLASS}`} />
          </label>
          <label className="block text-sm font-medium text-ink-2">
            Department
            <input maxLength={60} value={department} onChange={(e) => setDepartment(e.target.value)} className={`mt-1 w-full ${INPUT_CLASS}`} />
          </label>
        </div>
        <Button type="submit" variant="secondary" disabled={busy}>
          Save details
        </Button>
      </form>
      <form
        className="mt-4 flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void onSave({ new_password: password }, "Password reset. The employee was signed out everywhere.").then(() => setPassword(""));
        }}
      >
        <label className="block min-w-48 flex-1 text-sm font-medium text-ink-2">
          Reset password
          <input
            type="password"
            minLength={8}
            maxLength={128}
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="New password (8+ characters)"
            className={`mt-1 w-full ${INPUT_CLASS}`}
          />
        </label>
        <Button type="submit" variant="secondary" disabled={busy || password.length < 8}>
          Reset
        </Button>
      </form>
    </section>
  );
}

/** Per-document access for one employee: tick a restricted document to share it with this person directly. */
function AccessChecklist({ employee, onChanged }: { employee: EmployeeDetail; onChanged: () => void }) {
  const [documents, setDocuments] = useState<AdminDocument[] | null>(null);
  const [direct, setDirect] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const docs = (await adminListDocuments()).filter((d) => d.status === "ready");
        const restricted = docs.filter((d) => d.visibility === "restricted");
        const perms = await Promise.all(restricted.map((d) => getPermissions(d.id)));
        const mine = new Set<string>();
        perms.forEach((p) => p.users.some((u) => u.id === employee.id) && mine.add(p.document_id));
        setDirect(mine);
        setDocuments(docs);
      } catch (err) {
        setError(errorMessage(err));
      }
    })();
  }, [employee.id]);

  const toggleDoc = async (doc: AdminDocument, allowed: boolean) => {
    setSaving(doc.id);
    setError(null);
    try {
      // The server replaces a document's whole access list, so start from its current list.
      const current = await getPermissions(doc.id);
      await setPermissions(doc.id, withEmployee(current, employee.id, allowed));
      setDirect((s) => {
        const next = new Set(s);
        if (allowed) next.add(doc.id);
        else next.delete(doc.id);
        return next;
      });
      setDocuments((await adminListDocuments()).filter((d) => d.status === "ready")); // fresh "who can read" labels
      onChanged();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(null);
    }
  };

  const viaDepartment = (doc: AdminDocument) =>
    doc.visibility === "restricted" && !direct.has(doc.id) && employee.documents.some((d) => d.id === doc.id);

  return (
    <section>
      <SectionTitle>Document access</SectionTitle>
      {error && <Banner tone="error">{error}</Banner>}
      {!documents && !error && <Spinner label="Loading documents..." />}
      {documents?.length === 0 && <p className="text-sm text-muted">There are no processed documents yet.</p>}
      {documents && documents.length > 0 && (
        <ul className="divide-y divide-line rounded-lg border border-line">
          {documents.map((doc) => (
            <li key={doc.id} className="flex items-center gap-3 px-3 py-2 text-sm">
              {doc.visibility === "company" ? (
                <>
                  <span className="min-w-0 flex-1 truncate text-ink-2" title={doc.filename}>{doc.filename}</span>
                  <Badge kind="good">whole company</Badge>
                </>
              ) : (
                <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2">
                  <input
                    type="checkbox"
                    checked={direct.has(doc.id)}
                    disabled={saving === doc.id}
                    onChange={(e) => void toggleDoc(doc, e.target.checked)}
                    className="h-4 w-4 accent-[var(--color-accent)]"
                  />
                  <span className="min-w-0 flex-1 truncate text-ink-2" title={doc.filename}>{doc.filename}</span>
                  {viaDepartment(doc) && <Badge kind="processing">via department</Badge>}
                  <span className="text-xs text-muted">{describeAccess(doc)}</span>
                </label>
              )}
            </li>
          ))}
        </ul>
      )}
      <p className="mt-2 text-xs text-muted">
        Ticking a document shares it with this person only. To share with a whole department, use the document's “Who can read it” tab.
      </p>
    </section>
  );
}
