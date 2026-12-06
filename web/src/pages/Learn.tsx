import { LEARN } from "../content/learn";
import { GLOSSARY } from "../content/glossary";

export function Learn({ slug }: { slug?: string }) {
  const page = LEARN.find((l) => l.slug === slug);
  const i = page ? LEARN.indexOf(page) : -1;
  return (
    <section className="section">
      <div className="wrap">
        <p className="eyebrow">/ Grid basics <i>· ten pages, two minutes each</i></p>
        <div className="learn">
          <nav className="learn-nav" aria-label="Grid basics pages">
            {LEARN.map((l, k) => (
              <a key={l.slug} href={`#/learn/${l.slug}`} aria-current={l.slug === slug ? "page" : undefined}>
                {String(k + 1).padStart(2, "0")} · {l.title}
              </a>
            ))}
            <a href="#/learn/glossary" aria-current={slug === "glossary" ? "page" : undefined}>All terms (glossary)</a>
          </nav>
          <article className="prose">
            {page ? (
              <>
                <h2>{page.title}</h2>
                <div dangerouslySetInnerHTML={{ __html: page.html }} />
                <div className="btn-row">
                  {i > 0 && <a className="btn" href={`#/learn/${LEARN[i - 1].slug}`}>← {LEARN[i - 1].title}</a>}
                  {i < LEARN.length - 1
                    ? <a className="btn btn-primary" href={`#/learn/${LEARN[i + 1].slug}`}>Next: {LEARN[i + 1].title} →</a>
                    : <a className="btn btn-primary" href="#/check/plant">Try a connection check →</a>}
                </div>
              </>
            ) : slug === "glossary" ? (
              <>
                <h2>Glossary</h2>
                {Object.entries(GLOSSARY).map(([k, t]) => (
                  <p key={k}><b style={{ color: "var(--ink)" }}>{t.name}.</b> {t.short} {t.long || ""}{" "}
                    {t.learn && <a href={`#/learn/${t.learn}`} style={{ color: "var(--accent)" }}>More</a>}</p>
                ))}
              </>
            ) : (
              <>
                <h2>Start here</h2>
                <p>These pages explain, in plain English, what GridFold AI checks and how to read its answers. Each takes about two minutes.</p>
                <div className="btn-row"><a className="btn btn-primary" href={`#/learn/${LEARN[0].slug}`}>Start with: {LEARN[0].title} →</a></div>
              </>
            )}
          </article>
        </div>
      </div>
    </section>
  );
}
