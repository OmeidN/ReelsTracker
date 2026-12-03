import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type ContentRow, type PostLatest, type Suggestion } from "../api";
import { PLATFORM_COLOR, PLATFORM_LABEL, num, shortDate } from "../format";

const label = (p: { title: string | null; caption: string | null; platform_video_id: string }) =>
  p.title ?? p.caption ?? p.platform_video_id;

function PlatformTag({ platform }: { platform: PostLatest["platform"] }) {
  return (
    <span className="pill"><span className="swatch" style={{ background: PLATFORM_COLOR[platform] }} />{PLATFORM_LABEL[platform]}</span>
  );
}

export default function Linking({ onChange }: { onChange: () => void }) {
  const [sugg, setSugg] = useState<Suggestion[] | null>(null);
  const [unlinked, setUnlinked] = useState<PostLatest[]>([]);
  const [items, setItems] = useState<ContentRow[]>([]);
  const [msg, setMsg] = useState<string | null>(null);

  const load = () => {
    api.suggestions().then(setSugg);
    api.posts(true).then(setUnlinked);
    api.content().then((c) => setItems(c.items.filter((it) => it.id != null)));
  };
  useEffect(load, []);
  const done = (m: string) => { setMsg(m); load(); onChange(); };

  const accept = async (s: Suggestion) => {
    try {
      if (s.target_kind === "content_item") {
        await api.patchPost(s.post.id, { content_item_id: s.target.id });
        done(`Linked ${PLATFORM_LABEL[s.post.platform]} post to "${s.target.name}".`);
      } else {
        const name = prompt("Name for this content item", cleanName(label(s.target.platform === "youtube" ? s.target : s.post)));
        if (!name) return;
        await api.createContent(name, [s.post.id, s.target.id]);
        done(`Created "${name}".`);
      }
    } catch (e) { setMsg(String(e)); }
  };

  // De-duplicate A→B / B→A pairs.
  const seen = new Set<string>();
  const shownSugg = (sugg ?? []).filter((s) => {
    const k = s.target_kind === "post" ? [s.post.id, s.target.id].sort().join("-") : `${s.post.id}-c${s.target.id}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });

  return (
    <div>
      <h1>Link posts</h1>
      <div className="muted small" style={{ marginBottom: 16 }}>
        Group the same video's YouTube, TikTok and Instagram posts into one content item. Suggestions use publish time
        (within 48h) and title/caption similarity.
      </div>
      {msg && <div className="banner">{msg}</div>}

      <h2>Suggestions</h2>
      {sugg == null ? <div className="empty">Loading…</div> : shownSugg.length === 0 ? (
        <div className="empty card">No suggestions right now.</div>
      ) : (
        <div className="list">
          {shownSugg.map((s, i) => (
            <div className="list-item" key={i}>
              <PlatformTag platform={s.post.platform} />
              <span className="grow" title={label(s.post)}>{label(s.post)} <span className="kv">· {shortDate(s.post.published_at)}</span></span>
              <span className="muted">→</span>
              {s.target_kind === "post" ? (
                <>
                  <PlatformTag platform={s.target.platform} />
                  <span className="grow">{label(s.target)} <span className="kv">· {shortDate(s.target.published_at)}</span></span>
                </>
              ) : (
                <span className="grow">content item <b>{s.target.name}</b></span>
              )}
              <span className="kv" title="title similarity / hours between publish times">
                {Math.round(s.title_similarity * 100)}% similar{s.hours_apart != null ? ` · ${Math.round(s.hours_apart)}h apart` : ""}
              </span>
              <button className="btn primary" onClick={() => accept(s)}>Link</button>
            </div>
          ))}
        </div>
      )}

      <h2 className="section">Unlinked posts</h2>
      {unlinked.length === 0 ? <div className="empty card">Every post is linked.</div> : (
        <div className="list">
          {unlinked.map((p) => <ManualLink key={p.id} post={p} items={items} onDone={done} />)}
        </div>
      )}
    </div>
  );
}

function cleanName(s: string) {
  return s.replace(/#\w+/g, "").replace(/\s+/g, " ").trim();
}

function ManualLink({ post, items, onDone }: { post: PostLatest; items: ContentRow[]; onDone: (m: string) => void }) {
  const [target, setTarget] = useState("");
  const free = items.filter((it) => !it.platforms[post.platform]);
  const go = async () => {
    if (target === "__new") {
      const name = prompt("Name for the new content item", cleanName(label(post)));
      if (!name) return;
      const r = await api.createContent(name, [post.id]);
      onDone(`Created "${name}".`);
      return r;
    }
    if (!target) return;
    await api.patchPost(post.id, { content_item_id: Number(target) });
    onDone("Linked.");
  };
  return (
    <div className="list-item">
      <PlatformTag platform={post.platform} />
      <span className="grow" title={label(post)}>{label(post)}</span>
      <span className="kv">{shortDate(post.published_at)} · {num(post.views)} views</span>
      <select value={target} onChange={(e) => setTarget(e.target.value)}>
        <option value="">Link to…</option>
        <option value="__new">+ New content item</option>
        {free.map((it) => <option key={it.id!} value={it.id!}>{it.name}</option>)}
      </select>
      <button className="btn" onClick={go} disabled={!target}>Link</button>
      {post.content_item_id && <Link to={`/content/${post.content_item_id}`}>open</Link>}
    </div>
  );
}
