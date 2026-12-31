import { useEffect, useRef } from 'react';
import 'mathlive';

const MATH_BUTTONS = [
  { label: 'a/b', latex: '\\frac{#?}{#?}', title: 'Fraction' },
  { label: '√x', latex: '\\sqrt{#?}', title: 'Square Root' },
  { label: '∛x', latex: '\\sqrt[3]{#?}', title: 'Cube Root' },
  { label: 'x²', latex: '^{2}', title: 'Square / Superscript' },
  { label: 'xₙ', latex: '_{#?}', title: 'Subscript' },
  { label: 'π', latex: '\\pi', title: 'Pi' },
  { label: 'θ', latex: '\\theta', title: 'Theta' },
  { label: '∫', latex: '\\int_{#?}^{#?}', title: 'Integral' },
  { label: '∑', latex: '\\sum_{#?}^{#?}', title: 'Summation' },
  { label: 'sin θ', latex: '\\sin(\\theta)', title: 'Sine' },
  { label: 'cos θ', latex: '\\cos(\\theta)', title: 'Cosine' },
  { label: 'log x', latex: '\\log(x)', title: 'Logarithm' },
  { label: '°', latex: '^\\circ', title: 'Degree' },
  { label: '±', latex: '\\pm', title: 'Plus/Minus' },
  { label: '×', latex: '\\times', title: 'Multiply' },
  { label: '÷', latex: '\\div', title: 'Divide' },
  { label: '≤', latex: '\\le', title: 'Less than or equal' },
  { label: '≥', latex: '\\ge', title: 'Greater than or equal' },
  { label: '≠', latex: '\\ne', title: 'Not equal' },
  { label: '→', latex: '\\rightarrow', title: 'Arrow' },
  { label: 'Δ', latex: '\\Delta', title: 'Delta' },
  { label: 'α', latex: '\\alpha', title: 'Alpha' },
  { label: 'β', latex: '\\beta', title: 'Beta' },
  { label: '∞', latex: '\\infty', title: 'Infinity' },
];

export default function MathAnswerEditor({ value = '', onChange, disabled = false }) {
  const mfRef = useRef(null);

  useEffect(() => {
    const mf = mfRef.current;
    if (!mf) return;
    if (mf.value !== value) {
      mf.value = value;
    }
  }, [value]);

  useEffect(() => {
    const mf = mfRef.current;
    if (!mf) return;
    const handleInput = (evt) => {
      onChange(evt.target.value);
    };
    mf.addEventListener('input', handleInput);
    return () => mf.removeEventListener('input', handleInput);
  }, [onChange]);

  const insertLatex = (latex) => {
    if (disabled || !mfRef.current) return;
    mfRef.current.executeCommand(['insert', latex]);
    mfRef.current.focus();
    onChange(mfRef.current.value);
  };

  return (
    <div className="math-editor-box">
      <div className="math-toolbar">
        {MATH_BUTTONS.map((btn) => (
          <button
            key={btn.label}
            type="button"
            className="math-symbol-btn"
            title={btn.title}
            disabled={disabled}
            onClick={() => insertLatex(btn.latex)}
          >
            {btn.label}
          </button>
        ))}
      </div>

      <math-field
        ref={mfRef}
        read-only={disabled ? true : undefined}
        style={{
          width: '100%',
          minHeight: '58px',
          padding: '10px 12px',
          fontSize: '1.12rem',
          borderRadius: '10px',
          border: '1px solid #cbd5e1',
          background: disabled ? '#f8fafc' : '#ffffff',
          display: 'block',
        }}
      >
        {value}
      </math-field>

      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: '0.78rem', color: '#475569', marginTop: 6, flexWrap: 'wrap', gap: 6 }}>
        <span>LaTeX preview: <code>{value || '(empty)'}</code></span>
        {!disabled && value && (
          <button
            type="button"
            className="btn btn-outline btn-sm"
            style={{ padding: '2px 8px', fontSize: '0.74rem' }}
            onClick={() => {
              if (mfRef.current) mfRef.current.value = '';
              onChange('');
            }}
          >
            Clear
          </button>
        )}
      </div>
    </div>
  );
}
