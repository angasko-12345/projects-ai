import type { ReactNode } from "react"

/**
 * The engine writes a deliberately small Markdown subset: paragraphs, `- `
 * bullets, `### ` headings, **bold** and `code`, plus fenced blocks. This
 * renders exactly that, as React nodes, so no untrusted string ever becomes
 * HTML.
 */

function inline(text: string, keyPrefix: string): ReactNode[] {
  // Underscore emphasis only counts outside words, so `my_variable` stays literal.
  const parts = text.split(
    /(\*\*[^*]+\*\*|`[^`]+`|(?<![\w])_[^_\n]{1,300}_(?![\w]))/g
  )
  return parts.filter(Boolean).map((part, index) => {
    const key = `${keyPrefix}-${index}`
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={key}>{part.slice(2, -2)}</strong>
    }
    if (part.startsWith("_") && part.endsWith("_") && part.length > 2) {
      return <em key={key}>{part.slice(1, -1)}</em>
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return <code key={key}>{part.slice(1, -1)}</code>
    }
    return <span key={key}>{part}</span>
  })
}

export function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = []
  const segments = text.split("```")

  segments.forEach((segment, segmentIndex) => {
    if (segmentIndex % 2 === 1) {
      const body = segment.replace(/^[a-zA-Z0-9_+-]*\n/, "").replace(/\n$/, "")
      blocks.push(
        <pre className="code-block" key={`code-${segmentIndex}`}>
          {body}
        </pre>
      )
      return
    }

    const lines = segment.split("\n")
    let paragraph: string[] = []
    let bullets: string[] = []

    const flushParagraph = () => {
      if (!paragraph.length) return
      const joined = paragraph.join(" ")
      blocks.push(
        <p key={`p-${segmentIndex}-${blocks.length}`}>
          {inline(joined, `p-${segmentIndex}-${blocks.length}`)}
        </p>
      )
      paragraph = []
    }

    const flushBullets = () => {
      if (!bullets.length) return
      const items = bullets
      blocks.push(
        <ul key={`ul-${segmentIndex}-${blocks.length}`}>
          {items.map((item, index) => (
            <li key={`li-${index}`}>{inline(item, `li-${segmentIndex}-${index}`)}</li>
          ))}
        </ul>
      )
      bullets = []
    }

    for (const rawLine of lines) {
      const line = rawLine.trimEnd()
      if (!line.trim()) {
        flushParagraph()
        flushBullets()
        continue
      }
      if (line.startsWith("### ")) {
        flushParagraph()
        flushBullets()
        blocks.push(
          <h3 className="mt-1 mb-2 text-md font-medium" key={`h-${segmentIndex}-${blocks.length}`}>
            {inline(line.slice(4), `h-${segmentIndex}-${blocks.length}`)}
          </h3>
        )
        continue
      }
      if (line.startsWith("- ") || line.startsWith("* ")) {
        flushParagraph()
        bullets.push(line.slice(2))
        continue
      }
      flushBullets()
      paragraph.push(line)
    }
    flushParagraph()
    flushBullets()
  })

  return <div className="prose-r-agi text-md leading-[1.65]">{blocks}</div>
}
