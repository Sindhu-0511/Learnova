import { useEffect, useState } from 'react';
import { ArrowLeft, ArrowRight, Award, BarChart3, CheckCircle2, History, Sparkles, XCircle } from 'lucide-react';
import { api } from '../api';
import SafeMathText from './SafeMathText';

function ScoreDonut({ percentage, correct, incorrect, unanswered }) {
  const total = Math.max(1, correct + incorrect + unanswered);
  const r = 54;
  const circ = 2 * Math.PI * r;
  const correctLen = (correct / total) * circ;
  const incorrectLen = (incorrect / total) * circ;
  const unansweredLen = (unanswered / total) * circ;

  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 24, flexWrap: 'wrap' }}>
      <svg width="140" height="140" viewBox="0 0 140 140">
        <circle cx="70" cy="70" r={r} fill="none" stroke="#e2e8f0" strokeWidth="14" />
        {correct > 0 && (
          <circle
            cx="70"
            cy="70"
            r={r}
            fill="none"
            stroke="#10b981"
            strokeWidth="14"
            strokeDasharray={`${correctLen} ${circ}`}
            strokeDashoffset="0"
            transform="rotate(-90 70 70)"
          />
        )}
        {incorrect > 0 && (
          <circle
            cx="70"
            cy="70"
            r={r}
            fill="none"
            stroke="#ef4444"
            strokeWidth="14"
            strokeDasharray={`${incorrectLen} ${circ}`}
            strokeDashoffset={-correctLen}
            transform="rotate(-90 70 70)"
          />
        )}
        {unanswered > 0 && (
          <circle
            cx="70"
            cy="70"
            r={r}
            fill="none"
            stroke="#94a3b8"
            strokeWidth="14"
            strokeDasharray={`${unansweredLen} ${circ}`}
            strokeDashoffset={-(correctLen + incorrectLen)}
            transform="rotate(-90 70 70)"
          />
        )}
        <text x="70" y="68" textAnchor="middle" fontSize="22" fontWeight="800" fill="#0b2545">
          {Math.round(percentage)}%
        </text>
        <text x="70" y="86" textAnchor="middle" fontSize="11" fill="#475569">
          Score
        </text>
      </svg>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: '0.9rem' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ width: 12, height: 12, borderRadius: 3, background: '#10b981' }} />
          <span>Correct: <strong>{correct}</strong></span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ width: 12, height: 12, borderRadius: 3, background: '#ef4444' }} />
          <span>Incorrect: <strong>{incorrect}</strong></span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ width: 12, height: 12, borderRadius: 3, background: '#94a3b8' }} />
          <span>Unanswered: <strong>{unanswered}</strong></span>
        </div>
      </div>
    </div>
  );
}

export default function ResultDashboard({ result, student, onSelectResult, onStartAnother }) {
  const [history, setHistory] = useState([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [reviewIdx, setReviewIdx] = useState(0);

  useEffect(() => {
    setReviewIdx(0);
  }, [result]);

  useEffect(() => {
    setLoadingHistory(true);
    api
      .getMockTestHistory(student?.id || null)
      .then((rows) => setHistory(rows))
      .catch(() => {})
      .finally(() => setLoadingHistory(false));
  }, [student, result]);

  const handleOpenHistory = async (mockTestId) => {
    try {
      const full = await api.getMockTestResult(mockTestId);
      onSelectResult(full);
    } catch {
      // ignore
    }
  };

  const topics = Object.entries(result?.topic_breakdown || {});
  const chapters = Object.entries(result?.chapter_breakdown || {});

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 22 }}>
      {!result ? (
        <div className="card" style={{ textAlign: 'center', padding: 40 }}>
          <BarChart3 size={40} color="#2563eb" style={{ marginBottom: 12 }} />
          <h2 className="card-title">No Active Mock Test Result Selected</h2>
          <p className="card-subtitle">
            Complete an Online Mock Test or select a previous test from your Performance History below.
          </p>
          <button className="btn btn-primary" onClick={onStartAnother}>
            Go to Online Mock Test
          </button>
        </div>
      ) : (
        <>
          {result.evaluation_status === 'pending_review' && (
            <div className="alert" style={{ background: '#fffbeb', border: '1px solid #fbbf24', color: '#92400e', fontWeight: 600 }}>
              Evaluation Pending Manual Review — One or more descriptive or handwritten responses require administrator verification. Marks shown are provisional.
            </div>
          )}

          {result.percentage >= 100 && result.evaluation_status !== 'pending_review' && (
            <div className="ln-confetti-wrap">
              {[
                { left: '8%', bg: '#ec4899', delay: '0s' },
                { left: '18%', bg: '#7c3aed', delay: '0.4s' },
                { left: '32%', bg: '#0d9488', delay: '0.8s' },
                { left: '47%', bg: '#fbbf24', delay: '0.2s' },
                { left: '61%', bg: '#2563eb', delay: '0.6s' },
                { left: '75%', bg: '#fb7185', delay: '1.0s' },
                { left: '88%', bg: '#10b981', delay: '0.3s' },
              ].map((p, idx) => (
                <span
                  key={idx}
                  className="ln-confetti-piece"
                  style={{ left: p.left, background: p.bg, animationDelay: p.delay }}
                />
              ))}
              <div style={{ position: 'relative', zIndex: 1, display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
                <div style={{ width: 52, height: 52, borderRadius: 16, background: 'linear-gradient(135deg, #f59e0b, #ec4899)', color: '#fff', display: 'grid', placeItems: 'center' }}>
                  <Award size={28} />
                </div>
                <div>
                  <div style={{ fontSize: '1.35rem', fontWeight: 800, color: '#0b1536' }}>
                    Perfect Score! ({result.marks_obtained}/{result.total_marks}) 🎉
                  </div>
                  <div style={{ fontSize: '0.9rem', color: '#475569' }}>
                    Outstanding work! You achieved 100% on {result.subject}. Keep shining brighter with Learnova AI!
                  </div>
                </div>
              </div>
            </div>
          )}

          {Array.isArray(result.earned_achievements) && result.earned_achievements.length > 0 && (
            <div className="card" style={{ background: 'linear-gradient(135deg, #fffbeb 0%, #ffffff 100%)', border: '1px solid #fde68a' }}>
              <div style={{ fontWeight: 800, fontSize: '0.95rem', color: '#92400e', marginBottom: 8, display: 'flex', alignItems: 'center', gap: 6 }}>
                <Sparkles size={16} color="#f59e0b" /> New Achievements Unlocked!
              </div>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                {result.earned_achievements.map((a) => (
                  <span
                    key={a.code}
                    style={{
                      padding: '6px 12px',
                      borderRadius: 999,
                      background: a.color || '#f59e0b',
                      color: '#fff',
                      fontSize: '0.8rem',
                      fontWeight: 700,
                    }}
                  >
                    {a.title}
                  </span>
                ))}
              </div>
            </div>
          )}

          <div className="grid-4">
            <div className="card">
              <div style={{ fontSize: '0.82rem', color: '#475569', fontWeight: 600 }}>Marks Obtained</div>
              <div style={{ fontSize: '1.7rem', fontWeight: 800, color: '#1d4ed8', marginTop: 4 }}>
                {result.marks_obtained} / {result.total_marks}
              </div>
            </div>
            <div className="card">
              <div style={{ fontSize: '0.82rem', color: '#475569', fontWeight: 600 }}>Percentage</div>
              <div style={{ fontSize: '1.7rem', fontWeight: 800, color: '#0b2545', marginTop: 4 }}>
                {result.percentage}%
              </div>
            </div>
            <div className="card">
              <div style={{ fontSize: '0.82rem', color: '#475569', fontWeight: 600 }}>Correct / Incorrect</div>
              <div style={{ fontSize: '1.7rem', fontWeight: 800, color: '#047857', marginTop: 4 }}>
                {result.correct_count}{' '}
                <span style={{ fontSize: '1rem', color: '#b91c1c' }}>/ {result.incorrect_count}</span>
              </div>
            </div>
            <div className="card">
              <div style={{ fontSize: '0.82rem', color: '#475569', fontWeight: 600 }}>Unanswered / Time</div>
              <div style={{ fontSize: '1.5rem', fontWeight: 800, color: '#475569', marginTop: 4 }}>
                {result.unanswered_count} Qs
                <span style={{ fontSize: '0.95rem', fontWeight: 600, marginLeft: 8, color: '#1d4ed8' }}>
                  • {Math.floor((result.time_taken_seconds || 0) / 60)}m {(result.time_taken_seconds || 0) % 60}s
                </span>
              </div>
            </div>
          </div>

          <div className="grid-2">
            <div className="card">
              <h3 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Award size={18} color="#2563eb" /> Accuracy & Score Distribution
              </h3>
              <div style={{ marginTop: 14 }}>
                <ScoreDonut
                  percentage={result.percentage}
                  correct={result.correct_count}
                  incorrect={result.incorrect_count}
                  unanswered={result.unanswered_count}
                />
              </div>
            </div>

            <div className="card">
              <h3 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <BarChart3 size={18} color="#2563eb" /> Topic & Chapter Performance
              </h3>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 14 }}>
                {[...chapters, ...topics].map(([label, stats]) => {
                  const pct = stats.max > 0 ? Math.round((stats.obtained / stats.max) * 100) : 0;
                  return (
                    <div key={label}>
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          fontSize: '0.85rem',
                          marginBottom: 4,
                        }}
                      >
                        <span style={{ fontWeight: 600, color: '#0f172a' }}>{label}</span>
                        <span style={{ color: '#475569' }}>
                          {stats.obtained}/{stats.max} ({pct}%)
                        </span>
                      </div>
                      <div
                        style={{
                          height: 10,
                          borderRadius: 999,
                          background: '#e2e8f0',
                          overflow: 'hidden',
                        }}
                      >
                        <div
                          style={{
                            width: `${pct}%`,
                            height: '100%',
                            background: pct >= 70 ? '#10b981' : pct >= 45 ? '#3b82f6' : '#ef4444',
                            borderRadius: 999,
                          }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          <div
            className="card"
            style={{ background: 'linear-gradient(135deg, #eff6ff 0%, #ffffff 100%)' }}
          >
            <h3 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Sparkles size={18} color="#2563eb" /> AI Performance Feedback ({result.board} •{' '}
              {result.standard} • {result.subject})
            </h3>
            <p style={{ fontSize: '0.96rem', color: '#1e293b' }}>{result.ai_performance_feedback}</p>
          </div>

          <div className="card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14, flexWrap: 'wrap', gap: 10 }}>
              <h3 className="card-title" style={{ marginBottom: 0 }}>
                Question-Wise Evaluation (Question {reviewIdx + 1} of {result.question_evaluations.length})
              </h3>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {result.question_evaluations.map((q, idx) => (
                  <button
                    key={q.question_id}
                    type="button"
                    className={`palette-btn ${q.is_correct ? 'answered' : ''} ${
                      idx === reviewIdx ? 'current' : ''
                    }`}
                    style={{ width: 34, height: 34 }}
                    onClick={() => setReviewIdx(idx)}
                  >
                    {idx + 1}
                  </button>
                ))}
                <button className="btn btn-outline btn-sm" onClick={onStartAnother}>
                  Take Another Mock Test
                </button>
              </div>
            </div>

            {(() => {
              const ev = result.question_evaluations[reviewIdx];
              if (!ev) return null;
              return (
                <div
                  style={{
                    padding: 18,
                    borderRadius: 12,
                    border: '1px solid #dbe6f6',
                    background: '#ffffff',
                  }}
                >
                  <div className="question-header">
                    <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                      <span className="badge badge-blue">Q{reviewIdx + 1}</span>
                      <span className="badge badge-blue">{ev.question_type.replace('_', '-')}</span>
                      <span className="badge badge-blue">{ev.evaluation_method}</span>
                      <span
                        className={`badge ${
                          ev.verification_status === 'Officially verified' ||
                          ev.verification_status === 'Multiple-source cross-checked' ||
                          ev.verification_status === 'Officially verified answer' ||
                          ev.verification_status === 'Verified Official'
                            ? 'badge-green'
                            : ev.verification_status === 'Teacher/guide verified' ||
                              ev.verification_status === 'Teacher/guide reference answer' ||
                              ev.verification_status === 'Verified Educational Source' ||
                              ev.verification_status === 'Pending verification'
                            ? 'badge-blue'
                            : ev.verification_status === 'AI-generated suggested answer' || ev.verification_status === 'AI-Assisted'
                            ? 'badge-amber'
                            : 'badge-red'
                        }`}
                      >
                        {ev.verification_status || 'Answer unavailable'}
                      </span>
                    </div>
                    <span className={`badge ${ev.is_correct ? 'badge-green' : 'badge-red'}`}>
                      {ev.is_correct ? <CheckCircle2 size={14} /> : <XCircle size={14} />}
                      {ev.marks_awarded} / {ev.max_marks} Marks
                    </span>
                  </div>

                  <p style={{ fontWeight: 600, color: '#0f172a', marginBottom: 10, lineHeight: 1.7 }}>
                    <SafeMathText text={ev.question_text} />
                  </p>

                  {ev.extracted_handwriting_text && !['MCQ', 'fill_blank', 'true_false'].includes(ev.question_type) && (
                    <div style={{ fontSize: '0.88rem', color: '#1e40af', marginBottom: 6 }}>
                      <strong>Recognized Handwritten Answer:</strong> <SafeMathText text={ev.extracted_handwriting_text} />
                    </div>
                  )}

                  <div style={{ fontSize: '0.88rem', marginBottom: 6 }}>
                    <strong>Your Answer:</strong>{' '}
                    {ev.student_answer ? (
                      <SafeMathText text={ev.student_answer} />
                    ) : ev.extracted_handwriting_text ? (
                      <span>(Submitted as handwritten photo)</span>
                    ) : (
                      <span style={{ color: '#94a3b8', fontStyle: 'italic' }}>Unanswered</span>
                    )}
                  </div>

                  <div style={{ fontSize: '0.88rem', marginBottom: 6, color: ev.verification_status === 'Unverified' ? '#b91c1c' : '#047857' }}>
                    <strong>Correct / Expected Answer:</strong> <SafeMathText text={ev.correct_answer} />
                  </div>

                  {ev.formula && (
                    <div style={{ fontSize: '0.85rem', marginBottom: 6, padding: '6px 10px', background: '#f5f3ff', borderRadius: 8, border: '1px solid #ddd6fe', color: '#5b21b6' }}>
                      <strong>Formula:</strong> <SafeMathText text={ev.formula} />
                    </div>
                  )}

                  {ev.solution_steps && (
                    <div style={{ fontSize: '0.84rem', marginBottom: 6, padding: '8px 10px', background: '#f0fdfa', borderRadius: 8, border: '1px solid #99f6e4', color: '#115e59', whiteSpace: 'pre-line' }}>
                      <strong>Step-by-Step Solution:</strong>
                      {'\n'}
                      <SafeMathText text={ev.solution_steps} />
                    </div>
                  )}

                  <div style={{ fontSize: '0.82rem', color: '#475569', marginBottom: 6, display: 'flex', gap: 12, flexWrap: 'wrap' }}>
                    <span>
                      <strong>Answer Source:</strong> {ev.answer_source_label || ev.answer_source_type || 'Unverified'}
                    </span>
                    {ev.extraction_confidence > 0 && (
                      <span>
                        <strong>Confidence:</strong> {Math.round(ev.extraction_confidence * 100)}%
                      </span>
                    )}
                    {ev.answer_source_url && (
                      <a href={ev.answer_source_url} target="_blank" rel="noreferrer" style={{ color: '#2563eb' }}>
                        View Source
                      </a>
                    )}
                  </div>

                  <div style={{ fontSize: '0.88rem', color: '#475569', marginBottom: 6 }}>
                    <strong>Explanation:</strong> <SafeMathText text={ev.explanation} />
                  </div>

                  <div style={{ fontSize: '0.86rem', color: '#1e40af' }}>
                    <strong>Evaluator Feedback:</strong> {ev.feedback}
                  </div>

                  {ev.missed_points?.length > 0 && (
                    <div style={{ fontSize: '0.85rem', color: '#b91c1c', marginTop: 8 }}>
                      <strong>Points Missed:</strong>
                      <ul style={{ paddingLeft: 18, marginTop: 4 }}>
                        {ev.missed_points.map((mp, i) => (
                          <li key={i}>{mp}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      marginTop: 18,
                      paddingTop: 14,
                      borderTop: '1px solid #dbe6f6',
                    }}
                  >
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      disabled={reviewIdx === 0}
                      onClick={() => setReviewIdx((i) => i - 1)}
                    >
                      <ArrowLeft size={14} /> Previous Question
                    </button>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={reviewIdx === result.question_evaluations.length - 1}
                      onClick={() => setReviewIdx((i) => i + 1)}
                    >
                      Next Question <ArrowRight size={14} />
                    </button>
                  </div>
                </div>
              );
            })()}
          </div>
        </>
      )}

      {/* Performance History */}
      <div className="card">
        <h3 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <History size={18} color="#2563eb" /> Saved Mock Test History
        </h3>
        <div className="table-wrap" style={{ marginTop: 10 }}>
          <table>
            <thead>
              <tr>
                <th>Board</th>
                <th>Std</th>
                <th>Subject</th>
                <th>Marks</th>
                <th>Score %</th>
                <th>Date</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {loadingHistory && (
                <tr>
                  <td colSpan={7}>Loading history...</td>
                </tr>
              )}
              {!loadingHistory && history.length === 0 && (
                <tr>
                  <td colSpan={7} style={{ color: '#64748b', textAlign: 'center' }}>
                    No completed mock tests saved yet.
                  </td>
                </tr>
              )}
              {history.map((h) => (
                <tr key={h.mock_test_id}>
                  <td>{h.board}</td>
                  <td>{h.standard}</td>
                  <td style={{ fontWeight: 600 }}>{h.subject}</td>
                  <td>
                    {h.marks_obtained} / {h.total_marks}
                  </td>
                  <td>
                    <span className="badge badge-blue">{h.percentage}%</span>
                  </td>
                  <td style={{ fontSize: '0.82rem', color: '#475569' }}>
                    {new Date(h.evaluated_at).toLocaleString()}
                  </td>
                  <td>
                    <button
                      className="btn btn-outline btn-sm"
                      onClick={() => handleOpenHistory(h.mock_test_id)}
                    >
                      View Report
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
