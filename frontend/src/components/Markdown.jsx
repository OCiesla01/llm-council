import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';

/** Plain text of a React node tree (the code inside a <pre>). */
function nodeText(node) {
  if (node == null || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(nodeText).join('');
  return nodeText(node.props?.children);
}

const FEEDBACK_MS = 1500;

function CodeBlock({ children }) {
  const [state, setState] = useState('idle'); // idle | copied | failed
  const timer = useRef(null);

  useEffect(() => () => clearTimeout(timer.current), []);

  const copy = async () => {
    let next = 'copied';
    try {
      await navigator.clipboard.writeText(nodeText(children).replace(/\n$/, ''));
    } catch {
      next = 'failed';
    }
    setState(next);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setState('idle'), FEEDBACK_MS);
  };

  return (
    <div className="code-block">
      <pre>{children}</pre>
      <button
        type="button"
        className={`code-copy${state === 'copied' ? ' is-done' : ''}`}
        aria-label={state === 'copied' ? 'Copied' : state === 'failed' ? 'Copy failed' : 'Copy code'}
        onClick={copy}
      >
        {state === 'copied' ? 'Copied' : state === 'failed' ? 'Failed' : 'Copy'}
      </button>
    </div>
  );
}

const COMPONENTS = { pre: CodeBlock };

/** ReactMarkdown with a copy button on code blocks. Wrap in .markdown-content as before. */
export default function Markdown({ children }) {
  return <ReactMarkdown components={COMPONENTS}>{children}</ReactMarkdown>;
}
