import { lazy, Suspense } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

const LazyCodeBlock = lazy(() => import('./CodeBlock'));

export default function MarkdownView({ content }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        code({ inline, className, children, ...props }) {
          const match = /language-(\w+)/.exec(className || '');
          if (!inline && match) {
            return (
              <Suspense
                fallback={(
                  <pre className="cf-pre-block">
                    <code>{String(children).replace(/\n$/, '')}</code>
                  </pre>
                )}
              >
                <LazyCodeBlock language={match[1]} {...props}>
                  {String(children).replace(/\n$/, '')}
                </LazyCodeBlock>
              </Suspense>
            );
          }
          return (
            <code className={className} {...props}>
              {children}
            </code>
          );
        },
      }}
    >
      {content || 'No review content returned.'}
    </ReactMarkdown>
  );
}
