import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter';
import { oneLight } from 'react-syntax-highlighter/dist/esm/styles/prism';

export default function CodeBlock({ language, children, ...props }) {
  return (
    <SyntaxHighlighter
      style={oneLight}
      language={language}
      PreTag="div"
      {...props}
    >
      {children}
    </SyntaxHighlighter>
  );
}
