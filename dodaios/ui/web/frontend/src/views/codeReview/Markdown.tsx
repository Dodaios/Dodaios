import ReactMarkdown from "react-markdown";
import { openExternalUrl, safeHttpUrl } from "@/lib/openExternal";

// Contributor content never mounts chat actions, live embeds or remote tracking images.
export function Markdown({ text }: { text: string }) {
  return <div className="cr-prose prose prose-sm prose-neutral max-w-none dark:prose-invert">
    <ReactMarkdown skipHtml components={{
      img: ({ alt }) => <span>{alt}</span>,
      a: ({ href, children }) => safeHttpUrl(href) ?
        <button className="cr-link" onClick={() => void openExternalUrl(href!)}>{children}</button> : <span>{children}</span>,
    }}>{text}</ReactMarkdown>
  </div>;
}
