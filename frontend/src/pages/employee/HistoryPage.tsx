import { useCallback, useEffect, useState, type FormEvent } from "react";

import { deleteConversation, errorMessage, listConversations, renameConversation } from "../../api/client";
import type { ConversationOut } from "../../api/types";
import { ConfirmDialog, Modal } from "../../components/dialogs";
import { Banner, Button, Card, EmptyState, formatDate, INPUT_CLASS, Icon, PageTitle, Spinner } from "../../components/ui";
import { hrefFor } from "../../lib/routes";

/** Your past conversations. Only you can see them (the server answers 404 for anyone else's). */
export function EmployeeHistoryPage() {
  const [items, setItems] = useState<ConversationOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toDelete, setToDelete] = useState<ConversationOut | null>(null);
  const [toRename, setToRename] = useState<ConversationOut | null>(null);
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setItems(await listConversations());
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const confirmDelete = async () => {
    if (!toDelete) return;
    setBusy(true);
    try {
      await deleteConversation(toDelete.id);
      setToDelete(null);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
      setToDelete(null);
    } finally {
      setBusy(false);
    }
  };

  const rename = async (event: FormEvent) => {
    event.preventDefault();
    if (!toRename) return;
    setBusy(true);
    try {
      await renameConversation(toRename.id, title.trim());
      setToRename(null);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageTitle title="Chat History" subtitle="Your earlier conversations. Open one to continue it." />
      {error && (
        <div className="mb-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}
      <Card>
        {items === null && !error && <Spinner label="Loading..." />}
        {items?.length === 0 && (
          <EmptyState title="No conversations yet" icon="history">
            Start one from AI Document Chat and it will be saved here.
          </EmptyState>
        )}
        {items && items.length > 0 && (
          <ul className="divide-y divide-line">
            {items.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center gap-3 py-3">
                <a href={hrefFor("/employee/chat", { c: c.id })} className="min-w-0 flex-1">
                  <p className="truncate font-medium text-ink hover:text-accent">{c.title}</p>
                  <p className="text-xs text-muted">
                    {c.message_count} {c.message_count === 1 ? "message" : "messages"} · updated {formatDate(c.updated_at)}
                  </p>
                </a>
                <Button
                  variant="ghost"
                  onClick={() => {
                    setToRename(c);
                    setTitle(c.title);
                  }}
                  aria-label={`Rename ${c.title}`}
                >
                  <Icon name="edit" />
                  Rename
                </Button>
                <Button variant="danger" onClick={() => setToDelete(c)} aria-label={`Delete ${c.title}`}>
                  <Icon name="trash" />
                  Delete
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>

      {toDelete && (
        <ConfirmDialog
          title="Delete this conversation?"
          confirmLabel="Delete"
          busy={busy}
          onCancel={() => setToDelete(null)}
          onConfirm={() => void confirmDelete()}
          message={
            <p>
              <strong>{toDelete.title}</strong> and all its answers will be removed. This cannot be undone.
            </p>
          }
        />
      )}
      {toRename && (
        <Modal
          title="Rename conversation"
          onClose={() => setToRename(null)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setToRename(null)} disabled={busy}>
                Cancel
              </Button>
              <Button type="submit" form="rename-conversation" disabled={busy || !title.trim()}>
                Save
              </Button>
            </>
          }
        >
          <form id="rename-conversation" onSubmit={rename}>
            <label className="block text-sm font-medium text-ink-2">
              Title
              <input autoFocus maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} className={`mt-1 w-full ${INPUT_CLASS}`} />
            </label>
          </form>
        </Modal>
      )}
    </div>
  );
}
