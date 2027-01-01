import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Calculator,
  Camera,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  FileText,
  Send,
} from 'lucide-react';
import { api } from '../api';
import MathAnswerEditor from './MathAnswerEditor';
import HandwrittenUpload from './HandwrittenUpload';

function formatTime(seconds) {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

export default function MockTestRunner({
  selectedBoard,
  setSelectedBoard,
  selectedStandard,
  setSelectedStandard,
  selectedMedium,
  setSelectedMedium,
  selectedSubject,
  setSelectedSubject,
  student,
  datasetVersion,
  onTestSubmitted,
}) {
  const [syllabus, setSyllabus] = useState(null);
  const [examMode, setExamMode] = useState('board_pattern'); // 'board_pattern' | 'custom'
  const [testMode, setTestMode] = useState('chapter');
  const [selectedChapterIds, setSelectedChapterIds] = useState([]);
  const [selectedQuestionTypes, setSelectedQuestionTypes] = useState([]);
  const [numQuestions, setNumQuestions] = useState(10);
  const [targetTotalMarks, setTargetTotalMarks] = useState('');
  const [durationMinutes, setDurationMinutes] = useState(30);

  const [activeTest, setActiveTest] = useState(null);
  const [currentIndex, setCurrentIndex] = useState(0);
  // answers[qId] = { text, mode, images }
  const [answers, setAnswers] = useState({});
  const [markedForReview, setMarkedForReview] = useState({});
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [showConfirmModal, setShowConfirmModal] = useState(false);

  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [useCustomSubject, setUseCustomSubject] = useState(false);
  const [customSubjectInput, setCustomSubjectInput] = useState('');
  const [fetchJob, setFetchJob] = useState(null); // { job_id, status, progress_percent, current_step, message }
  const [unavailableInfo, setUnavailableInfo] = useState(null);
  const TERMINAL_JOB_STATUSES = ['Completed', 'PartialSuccess', 'NoResults', 'SourceUnavailable', 'Failed'];
  const executeStartTestRef = useRef(null);
  const pollTicksRef = useRef({ jobId: null, ticks: 0 });
  const retriedJobIdRef = useRef(null);
  const MAX_POLL_TICKS = 60; // 60 * 2s = 2 minutes max

  useEffect(() => {
    let active = true;
    api
      .getSyllabus(selectedBoard, selectedStandard, selectedMedium)
      .then((data) => {
        if (!active) return;
        setSyllabus(data);
        const allSubjs = data.subjects || [];
        const match = allSubjs.find((s) => s.subject === selectedSubject);
        if (match) {
          setSelectedChapterIds(match.chapters?.[0] ? [match.chapters[0].id] : []);
        } else if (!selectedSubject) {
          const target =
            allSubjs.find((s) => s.question_count > 0) ||
            allSubjs.find((s) => s.chapters?.length > 0) ||
            allSubjs[0];
          if (target) {
            setSelectedSubject(target.subject);
            setSelectedChapterIds(target.chapters?.[0] ? [target.chapters[0].id] : []);
          } else {
            setSelectedChapterIds([]);
          }
        } else {
          setSelectedChapterIds([]);
        }
      })
      .catch((err) => {
        if (active) setError(err.message);
      });
    return () => {
      active = false;
    };
  }, [selectedBoard, selectedStandard, selectedMedium, datasetVersion]);

  useEffect(() => {
    if (!syllabus || !selectedSubject) return;
    const item = (syllabus.subjects || []).find((s) => s.subject === selectedSubject);
    const chs = item?.chapters || [];
    setSelectedChapterIds(chs[0] ? [chs[0].id] : []);
  }, [selectedSubject, syllabus]);

  // Poll async resource fetch job (HTTP 202) until completion, timeout, or failure
  const activeFetchJobId = fetchJob?.job_id ?? fetchJob?.id;
  useEffect(() => {
    if (!activeFetchJobId) return;
    if (TERMINAL_JOB_STATUSES.includes(fetchJob.status)) return;

    if (pollTicksRef.current.jobId !== activeFetchJobId) {
      pollTicksRef.current = { jobId: activeFetchJobId, ticks: 0 };
    }
    const timer = setInterval(async () => {
      pollTicksRef.current.ticks += 1;
      if (pollTicksRef.current.ticks > MAX_POLL_TICKS) {
        clearInterval(timer);
        setFetchJob((prev) => (prev ? { ...prev, status: 'Failed', current_step: 'Timed out waiting for background fetch job.' } : prev));
        setUnavailableInfo({
          error: 'source_unavailable',
          error_kind: 'timeout',
          retryable: true,
          message: 'Timed out waiting for official resource fetch (2 minutes). Please try again later.',
          checked_sources: [],
          details: `Job #${activeFetchJobId} did not complete within ${MAX_POLL_TICKS * 2} seconds.`,
        });
        return;
      }
      try {
        const latest = await api.getResourceJob(activeFetchJobId);
        setFetchJob({ ...latest, job_id: latest.id ?? activeFetchJobId });
        if (latest.status === 'Completed' || latest.status === 'PartialSuccess') {
          clearInterval(timer);
          const freshSyl = await api.getSyllabus(selectedBoard, selectedStandard, selectedMedium);
          setSyllabus(freshSyl);
          if (
            retriedJobIdRef.current !== activeFetchJobId &&
            ((latest.imported_count || 0) > 0 || (latest.result_summary?.questions_extracted || 0) > 0)
          ) {
            retriedJobIdRef.current = activeFetchJobId;
            await executeStartTestRef.current?.(true);
          } else {
            const sum = latest.result_summary || {};
            setUnavailableInfo({
              error: sum.error_kind ? 'source_unavailable' : 'resource_unavailable',
              error_kind: sum.error_kind || null,
              failed_domains: sum.failed_domains || [],
              retryable: true,
              message: latest.current_step || 'No new verified questions were extracted from official sources.',
              checked_sources: sum.queried_sources || sum.sources_checked || [],
              details: latest.error_message || '',
            });
          }
        } else if (latest.status === 'SourceUnavailable' || latest.status === 'NoResults' || latest.status === 'Failed') {
          clearInterval(timer);
          const sum = latest.result_summary || {};
          setUnavailableInfo({
            error: latest.status === 'NoResults' ? 'resource_unavailable' : 'source_unavailable',
            error_kind: sum.error_kind || (latest.status === 'SourceUnavailable' ? 'dns_error' : null),
            failed_domains: sum.failed_domains || [],
            retryable: true,
            message: latest.current_step || 'Official sources could not be reached for this selection.',
            checked_sources: sum.queried_sources || sum.sources_checked || [],
            details: latest.error_message || '',
          });
        }
      } catch (err) {
        clearInterval(timer);
        setError(err.message);
      }
    }, 2000);

    return () => clearInterval(timer);
  }, [activeFetchJobId, fetchJob?.status, selectedBoard, selectedStandard, selectedMedium]);

  useEffect(() => {
    if (!activeTest || submitting) return;
    if (secondsLeft <= 0) {
      handleFinalSubmit();
      return;
    }
    const timer = setInterval(() => {
      setSecondsLeft((prev) => prev - 1);
    }, 1000);
    return () => clearInterval(timer);
  }, [activeTest, secondsLeft, submitting]);

  const subjectItems = syllabus?.subjects || [];
  const activeSubjectItem = subjectItems.find((s) => s.subject === selectedSubject);
  const chapters = activeSubjectItem?.chapters || [];
  const readySubjects = subjectItems.filter((s) => s.question_count > 0);
  const isMathSubject = selectedSubject?.toLowerCase().includes('math');

  const getAnswerState = (qId) =>
    answers[qId] || {
      text: '',
      mode: isMathSubject ? 'math_latex' : 'text',
      images: [],
    };

  const updateAnswerState = (qId, patch) => {
    setAnswers((prev) => ({
      ...prev,
      [qId]: { ...getAnswerState(qId), ...patch },
    }));
  };

  const toggleChapterSelection = (id) => {
    setSelectedChapterIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const toggleQuestionType = (qt) => {
    setSelectedQuestionTypes((prev) =>
      prev.includes(qt) ? prev.filter((item) => item !== qt) : [...prev, qt]
    );
  };

  const executeStartTest = async (isRetry = false) => {
    const effectiveSubject = (customSubjectInput.trim() || selectedSubject || '').trim();
    if (!effectiveSubject) {
      setError('Please select or enter a subject name.');
      return;
    }
    const effectiveMode =
      !isRetry && testMode === 'chapter' && selectedChapterIds.length === 0
        ? (activeSubjectItem?.question_count > 0 ? 'chapter' : 'full_syllabus')
        : (isRetry && activeSubjectItem?.question_count === 0 ? 'full_syllabus' : testMode);

    if (effectiveMode === 'chapter' && selectedChapterIds.length === 0 && activeSubjectItem?.question_count > 0) {
      setError('Please select at least one chapter for a chapter-wise mock test.');
      return;
    }
    setLoading(true);
    setError('');
    setUnavailableInfo(null);
    if (!isRetry) setFetchJob(null);
    try {
      const { status, data } = await api.startMockTest({
        student_id: student?.id || null,
        board: selectedBoard,
        standard: selectedStandard,
        medium: selectedMedium,
        subject: effectiveSubject,
        test_mode: isRetry ? 'full_syllabus' : effectiveMode,
        exam_mode: examMode,
        chapter_ids: !isRetry && effectiveMode === 'chapter' ? selectedChapterIds : [],
        question_types: examMode === 'custom' ? selectedQuestionTypes : [],
        num_questions: Number(numQuestions),
        target_total_marks: targetTotalMarks ? Number(targetTotalMarks) : null,
        duration_minutes: Number(durationMinutes),
      });

      if (status === 202) {
        // Backend queued live official resource discovery -> download -> parse -> import
        setFetchJob({
          id: data.job_id,
          job_id: data.job_id,
          status: data.status || 'Discovering',
          progress_percent: data.progress_percent || 10,
          current_step: data.current_step || data.message || 'Fetching official resources...',
          message: data.message,
        });
        return;
      }

      setFetchJob(null);
      setActiveTest(data);
      setCurrentIndex(0);
      setAnswers({});
      setMarkedForReview({});
      setSecondsLeft(data.duration_minutes * 60);
    } catch (err) {
      if (
        err.detail &&
        typeof err.detail === 'object' &&
        (err.detail.error === 'resource_unavailable' || err.detail.error === 'source_unavailable')
      ) {
        setUnavailableInfo(err.detail);
      } else {
        setError(err.message);
      }
    } finally {
      setLoading(false);
    }
  };

  executeStartTestRef.current = executeStartTest;

  const handleStartTest = () => executeStartTest(false);

  const handleFinalSubmit = async () => {
    if (!activeTest || submitting) return;
    setSubmitting(true);
    setShowConfirmModal(false);
    setError('');
    try {
      const payloadAnswers = activeTest.questions.map((q) => {
        const st = getAnswerState(q.id);
        return {
          question_id: q.id,
          student_answer: st.text || '',
          answer_format: q.question_type === 'MCQ' ? 'text' : st.mode,
          image_ids: st.mode === 'handwritten_image' ? st.images.map((i) => i.id) : [],
        };
      });
      const result = await api.submitMockTest(activeTest.mock_test_id, payloadAnswers);
      setActiveTest(null);
      onTestSubmitted(result);
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  if (!activeTest) {
    return (
      <div className="ln-page-enter" style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        <div className="ln-exam-hero">
          <div style={{ fontSize: '0.72rem', fontWeight: 800, textTransform: 'uppercase', letterSpacing: '0.08em', color: '#E8E3D8' }}>
            Online Examination Cockpit
          </div>
          <h2 style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: '1.52rem', fontWeight: 900, marginTop: 4 }}>
            <ClipboardCheck size={23} /> Online Mock Test Setup
          </h2>
          <p style={{ fontSize: '0.9rem', color: '#E8E3D8', marginTop: 4, maxWidth: 680 }}>
            Supports MCQs, descriptive answers, mathematical equations, and handwritten photo uploads. Calm distraction-free exam UI — results remain hidden until submission.
          </p>
        </div>

        <div className="ln-glass-card">
        {error && <div className="alert alert-error">{error}</div>}
        {fetchJob && !TERMINAL_JOB_STATUSES.includes(fetchJob.status) && (
          <div className="alert alert-info" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <strong>Fetching Official Educational Resources (Job #{fetchJob.job_id})</strong>
              <span className="badge badge-blue">{fetchJob.status} • {fetchJob.progress_percent || 0}%</span>
            </div>
            <div style={{ fontSize: '0.86rem' }}>{fetchJob.current_step}</div>
            <div style={{ height: 8, background: '#E8E3D8', borderRadius: 99, overflow: 'hidden' }}>
              <div
                style={{
                  width: `${Math.max(5, fetchJob.progress_percent || 5)}%`,
                  height: '100%',
                  background: '#263B35',
                  transition: 'width 0.4s ease',
                }}
              />
            </div>
          </div>
        )}
        {unavailableInfo && (
          <div
            className={`alert ${unavailableInfo.error === 'source_unavailable' ? 'alert-error' : 'alert-info'}`}
            style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 8 }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', flexWrap: 'wrap', gap: 8 }}>
              <strong>
                {unavailableInfo.error === 'source_unavailable' ? 'Source Unavailable' : 'No Verified Questions Found'}
                {unavailableInfo.error_kind ? ` (${unavailableInfo.error_kind})` : ''}
              </strong>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={handleStartTest}
                disabled={loading}
              >
                Retry Discovery
              </button>
            </div>
            <span>{unavailableInfo.message}</span>
            {unavailableInfo.failed_domains?.length > 0 && (
              <span style={{ fontSize: '0.82rem' }}>
                Unreachable domain(s): <strong>{unavailableInfo.failed_domains.join(', ')}</strong>
              </span>
            )}
            {unavailableInfo.checked_sources?.length > 0 && (
              <span style={{ fontSize: '0.82rem' }}>
                Checked official sources: {unavailableInfo.checked_sources.join(', ')}
              </span>
            )}
            {unavailableInfo.details && (
              <span style={{ fontSize: '0.8rem', opacity: 0.9 }}>{unavailableInfo.details}</span>
            )}
          </div>
        )}
        {activeSubjectItem && activeSubjectItem.question_count === 0 && !fetchJob && !unavailableInfo && (
          <div className="alert alert-info" style={{ flexWrap: 'wrap', justifyContent: 'space-between' }}>
            <span>
              No questions are cached yet for <strong>{selectedBoard}</strong> •{' '}
              <strong>{selectedStandard}</strong> • <strong>{selectedSubject}</strong>. Click{' '}
              <strong>Start Timed Mock Test</strong> to automatically discover and import official
              resources from government portals.
            </span>
            {readySubjects.length > 0 && (
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {readySubjects.map((rs) => (
                  <button
                    key={rs.subject}
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => setSelectedSubject(rs.subject)}
                  >
                    {rs.subject} ({rs.question_count} Qs)
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="answer-mode-tabs" style={{ marginBottom: 16 }}>
          <button
            type="button"
            className={`answer-mode-tab ${examMode === 'board_pattern' ? 'active' : ''}`}
            onClick={() => setExamMode('board_pattern')}
          >
            Mode A: Board Exam Pattern Mock Test
          </button>
          <button
            type="button"
            className={`answer-mode-tab ${examMode === 'custom' ? 'active' : ''}`}
            onClick={() => setExamMode('custom')}
          >
            Mode B: Customised Mock Test
          </button>
        </div>

        <div className="form-grid">
          <div className="form-group">
            <label className="form-label">Board</label>
            <select
              className="select"
              value="Tamil Nadu State Board"
              disabled
            >
              <option value="Tamil Nadu State Board">Tamil Nadu State Board</option>
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Standard</label>
            <select
              className="select"
              value={selectedStandard}
              onChange={(e) => setSelectedStandard(e.target.value)}
            >
              <option value="10th">10th Standard</option>
              <option value="11th">11th Standard</option>
              <option value="12th">12th Standard</option>
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Medium</label>
            <select
              className="select"
              value={selectedMedium}
              onChange={(e) => setSelectedMedium(e.target.value)}
            >
              <option value="English">English</option>
              <option value="Tamil">Tamil</option>
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Subject</label>
            <select
              className="select"
              value={useCustomSubject ? '__custom__' : selectedSubject}
              onChange={(e) => {
                if (e.target.value === '__custom__') {
                  setUseCustomSubject(true);
                  setCustomSubjectInput('');
                } else {
                  setUseCustomSubject(false);
                  setCustomSubjectInput('');
                  setSelectedSubject(e.target.value);
                }
              }}
            >
              {subjectItems.length === 0 && <option value="">No subjects imported yet (pick custom below)</option>}
              {subjectItems.map((s) => (
                <option key={s.subject} value={s.subject}>
                  {s.subject} ({s.chapter_count} ch • {s.question_count} Qs)
                </option>
              ))}
              <option value="__custom__">+ Discover Another Subject Dynamically...</option>
            </select>
            {(useCustomSubject || subjectItems.length === 0) && (
              <input
                className="input"
                style={{ marginTop: 6 }}
                placeholder="Type subject (e.g. Chemistry, Mathematics, Physics)..."
                value={customSubjectInput}
                onChange={(e) => {
                  setCustomSubjectInput(e.target.value);
                  setSelectedSubject(e.target.value);
                }}
              />
            )}
          </div>

          <div className="form-group">
            <label className="form-label">Test Mode</label>
            <select
              className="select"
              value={testMode}
              onChange={(e) => setTestMode(e.target.value)}
            >
              <option value="chapter">Chapter-Wise Mock Test</option>
              <option value="full_syllabus">Full-Syllabus Mock Test</option>
            </select>
          </div>

          {testMode === 'chapter' && (
            <div className="form-group" style={{ gridColumn: '1 / -1' }}>
              <label className="form-label">Select Chapter(s) (Single or Multiple)</label>
              {chapters.length === 0 ? (
                <div style={{ fontSize: '0.86rem', color: '#68665F' }}>No chapters available</div>
              ) : (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  {chapters.map((ch) => {
                    const checked = selectedChapterIds.includes(ch.id);
                    return (
                      <button
                        key={ch.id}
                        type="button"
                        className={`btn btn-sm ${checked ? 'btn-primary' : 'btn-outline'}`}
                        onClick={() => toggleChapterSelection(ch.id)}
                      >
                        Ch {ch.chapter_number}: {ch.chapter_name}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          <div className="form-group">
            <label className="form-label">Number of Questions</label>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
              {[10, 20, 30, 50].map((n) => (
                <button
                  key={n}
                  type="button"
                  className={`btn btn-sm ${Number(numQuestions) === n ? 'btn-primary' : 'btn-outline'}`}
                  onClick={() => setNumQuestions(n)}
                >
                  {n}
                </button>
              ))}
            </div>
            <input
              type="number"
              className="input"
              min={1}
              max={50}
              value={numQuestions}
              onChange={(e) => setNumQuestions(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="form-label">Target Total Marks (Optional)</label>
            <input
              type="number"
              className="input"
              min={1}
              max={200}
              placeholder="Auto"
              value={targetTotalMarks}
              onChange={(e) => setTargetTotalMarks(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="form-label">Duration (Minutes)</label>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
              {[15, 30, 60, 90].map((d) => (
                <button
                  key={d}
                  type="button"
                  className={`btn btn-sm ${Number(durationMinutes) === d ? 'btn-primary' : 'btn-outline'}`}
                  onClick={() => setDurationMinutes(d)}
                >
                  {d}m
                </button>
              ))}
            </div>
            <input
              type="number"
              className="input"
              min={5}
              max={180}
              value={durationMinutes}
              onChange={(e) => setDurationMinutes(e.target.value)}
            />
          </div>

          {examMode === 'custom' && (
            <div className="form-group" style={{ gridColumn: '1 / -1' }}>
              <label className="form-label">Question Types (Leave empty for all types)</label>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {[
                  { id: 'MCQ', label: 'MCQs' },
                  { id: 'fill_blank', label: 'Fill in Blanks' },
                  { id: 'true_false', label: 'True / False' },
                  { id: '1_mark', label: '1-Mark' },
                  { id: '2_mark', label: '2-Mark' },
                  { id: '3_mark', label: '3-Mark' },
                  { id: '5_mark', label: '5-Mark' },
                  { id: '10_mark', label: '10-Mark' },
                ].map((qt) => {
                  const active = selectedQuestionTypes.includes(qt.id);
                  return (
                    <button
                      key={qt.id}
                      type="button"
                      className={`btn btn-sm ${active ? 'btn-primary' : 'btn-outline'}`}
                      onClick={() => toggleQuestionType(qt.id)}
                    >
                      {qt.label}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        <div style={{ marginTop: 22, display: 'flex', justifyContent: 'flex-end' }}>
          <button
            className="btn btn-primary"
            style={{ background: '#263B35', border: '1px solid #A77B50', padding: '12px 24px', borderRadius: 10, fontWeight: 700 }}
            onClick={handleStartTest}
            disabled={loading || !(customSubjectInput.trim() || selectedSubject)}
          >
            <Clock size={16} />
            {loading ? 'Preparing Exam...' : 'Start Timed Mock Test'}
          </button>
        </div>
        </div>
      </div>
    );
  }

  const currentQ = activeTest.questions[currentIndex];
  const currentAns = getAnswerState(currentQ.id);
  const answeredCount = activeTest.questions.filter((q) => {
    const st = getAnswerState(q.id);
    return (st.text || '').trim() !== '' || (st.images && st.images.length > 0);
  }).length;
  const reviewCount = activeTest.questions.filter((q) => markedForReview[q.id]).length;
  const unansweredCount = activeTest.questions.length - answeredCount;

  const examProgressPct = activeTest.questions.length > 0 ? Math.round((answeredCount / activeTest.questions.length) * 100) : 0;

  return (
    <div className="ln-page-enter" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div
        className="ln-glass-card"
        style={{
          padding: '16px 22px',
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
          <div>
            <div style={{ fontWeight: 800, color: '#263B35', fontSize: '1.05rem' }}>
              {activeTest.board} • {activeTest.standard} • {activeTest.subject} Mock Test
            </div>
            <div style={{ fontSize: '0.82rem', color: '#68665F' }}>
              {activeTest.test_mode === 'chapter'
                ? `Chapter: ${activeTest.chapter_name}`
                : 'Full Syllabus'}{' '}
              • Total Marks: {activeTest.total_marks} • Answered: <strong>{answeredCount}/{activeTest.questions.length} ({examProgressPct}%)</strong>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <div className={`timer-box ${secondsLeft <= 120 ? 'urgent' : ''}`}>
              <Clock size={16} />
              <span>{formatTime(secondsLeft)}</span>
            </div>
            <button
              className="btn btn-primary"
              style={{ background: '#A65D45', borderColor: '#8C3E2A' }}
              onClick={() => setShowConfirmModal(true)}
              disabled={submitting}
            >
              <Send size={16} /> Submit Test
            </button>
          </div>
        </div>
        <div className="ln-exam-progress-track">
          <div className="ln-exam-progress-fill" style={{ width: `${Math.max(2, examProgressPct)}%` }} />
        </div>
      </div>

      {activeTest.shortage_note && (
        <div className="alert alert-info">{activeTest.shortage_note}</div>
      )}
      {error && <div className="alert alert-error">{error}</div>}

      <div className="exam-layout">
        <div className="question-card" style={{ marginBottom: 0 }}>
          <div className="question-header">
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <span className="badge badge-blue">
                Question {currentIndex + 1} of {activeTest.questions.length}
              </span>
              <span className="badge badge-blue">
                {currentQ.question_type.replace('_', '-')} • {currentQ.marks} Mark
                {currentQ.marks > 1 ? 's' : ''}
              </span>
            </div>
            <span className="badge badge-green">{currentQ.topic || 'General'}</span>
          </div>

          {currentQ.encoding_status === 'needs_review' && (
            <div className="alert alert-error" style={{ marginBottom: 12, fontSize: '0.85rem' }}>
              <AlertTriangle size={16} />
              <span>
                <strong>Requires Review:</strong> Extracted text could not be fully validated
                {currentQ.source_pdf ? ` (${currentQ.source_pdf}, p.${currentQ.page_number})` : ''}.
              </span>
            </div>
          )}

          <p style={{ fontSize: '1.08rem', fontWeight: 600, color: '#292B29', marginBottom: 16, lineHeight: 1.7 }}>
            {currentQ.question_text}
          </p>

          {currentQ.question_type === 'MCQ' && currentQ.options && Object.keys(currentQ.options).length >= 2 ? (
            <div className="mcq-options">
              {Object.entries(currentQ.options).map(([key, text]) => {
                const selected = currentAns.text === key;
                return (
                  <div
                    key={key}
                    className={`mcq-option ${selected ? 'selected' : ''}`}
                    onClick={() => updateAnswerState(currentQ.id, { text: key, mode: 'text' })}
                  >
                    <div className="option-key">{key}</div>
                    <div>{text}</div>
                  </div>
                );
              })}
            </div>
          ) : currentQ.question_type === 'MCQ' ? (
            <div style={{ marginTop: 10 }}>
              <input
                className="input"
                placeholder="Enter your chosen option letter (A, B, C, or D) or short answer..."
                value={currentAns.text}
                onChange={(e) => updateAnswerState(currentQ.id, { text: e.target.value, mode: 'text' })}
              />
              <div style={{ fontSize: '0.78rem', color: '#68665F', marginTop: 4 }}>
                MCQ answer entry — photo upload is disabled for objective questions.
              </div>
            </div>
          ) : currentQ.question_type === 'fill_blank' ? (
            <div style={{ marginTop: 10 }}>
              <input
                className="input"
                placeholder="Type the missing word or phrase..."
                value={currentAns.text}
                onChange={(e) => updateAnswerState(currentQ.id, { text: e.target.value, mode: 'text' })}
              />
            </div>
          ) : currentQ.question_type === 'true_false' ? (
            <div style={{ display: 'flex', gap: 12, marginTop: 10 }}>
              {['True', 'False'].map((opt) => (
                <button
                  key={opt}
                  type="button"
                  className={`btn ${currentAns.text === opt ? 'btn-primary' : 'btn-outline'}`}
                  onClick={() => updateAnswerState(currentQ.id, { text: opt, mode: 'text' })}
                >
                  {opt}
                </button>
              ))}
            </div>
          ) : (
            <div>
              <div className="answer-mode-tabs">
                <button
                  type="button"
                  className={`answer-mode-tab ${currentAns.mode === 'text' ? 'active' : ''}`}
                  onClick={() => updateAnswerState(currentQ.id, { mode: 'text' })}
                >
                  <FileText size={14} /> Type Answer
                </button>
                <button
                  type="button"
                  className={`answer-mode-tab ${currentAns.mode === 'math_latex' ? 'active' : ''}`}
                  onClick={() => updateAnswerState(currentQ.id, { mode: 'math_latex' })}
                >
                  <Calculator size={14} /> Math Equation Editor
                </button>
                <button
                  type="button"
                  className={`answer-mode-tab ${
                    currentAns.mode === 'handwritten_image' ? 'active' : ''
                  }`}
                  onClick={() => updateAnswerState(currentQ.id, { mode: 'handwritten_image' })}
                >
                  <Camera size={14} /> Upload Handwritten Photo
                </button>
              </div>

              {currentAns.mode === 'text' && (
                <textarea
                  className="textarea"
                  style={{ minHeight: 160 }}
                  placeholder="Type your detailed textbook answer here..."
                  value={currentAns.text}
                  onChange={(e) => updateAnswerState(currentQ.id, { text: e.target.value })}
                />
              )}

              {currentAns.mode === 'math_latex' && (
                <MathAnswerEditor
                  value={currentAns.text}
                  onChange={(val) => updateAnswerState(currentQ.id, { text: val })}
                />
              )}

              {currentAns.mode === 'handwritten_image' && (
                <HandwrittenUpload
                  uploadedImages={currentAns.images}
                  onImagesChange={(imgs) => updateAnswerState(currentQ.id, { images: imgs })}
                />
              )}
            </div>
          )}

          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 10,
              marginTop: 22,
              paddingTop: 16,
              borderTop: '1px solid #E1DDD2',
            }}
          >
            <button
              className="btn btn-outline"
              disabled={currentIndex === 0}
              onClick={() => setCurrentIndex((i) => i - 1)}
            >
              <ArrowLeft size={16} /> Previous
            </button>

            <button
              type="button"
              className="btn btn-outline"
              onClick={() =>
                setMarkedForReview((prev) => ({
                  ...prev,
                  [currentQ.id]: !prev[currentQ.id],
                }))
              }
            >
              {markedForReview[currentQ.id] ? 'Unmark Review' : 'Mark for Review'}
            </button>

            <button
              className="btn btn-primary"
              disabled={currentIndex === activeTest.questions.length - 1}
              onClick={() => setCurrentIndex((i) => i + 1)}
            >
              Next <ArrowRight size={16} />
            </button>
          </div>
        </div>

        <div className="card">
          <div style={{ fontWeight: 700, color: '#1B2A26', marginBottom: 4 }}>
            Question Navigation
          </div>
          <div style={{ fontSize: '0.82rem', color: '#68665F' }}>
            Attempted: <strong>{answeredCount}</strong> • Unanswered: <strong>{unansweredCount}</strong> • Review: <strong>{reviewCount}</strong>
          </div>

          <div className="palette-grid">
            {activeTest.questions.map((q, idx) => {
              const st = getAnswerState(q.id);
              const isAnswered =
                (st.text || '').trim() !== '' || (st.images && st.images.length > 0);
              const isReview = Boolean(markedForReview[q.id]);
              const isCurrent = idx === currentIndex;
              return (
                <button
                  key={q.id}
                  className={`palette-btn ${isAnswered ? 'answered' : ''} ${
                    isReview ? 'review' : ''
                  } ${isCurrent ? 'current' : ''}`}
                  onClick={() => setCurrentIndex(idx)}
                >
                  {idx + 1}
                </button>
              );
            })}
          </div>

          <div style={{ fontSize: '0.78rem', color: '#68665F', display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <CheckCircle2 size={13} color="#263B35" /> Attempted
            </span>
            <span>• Amber: Review</span>
            <span>• White: Unanswered</span>
          </div>
        </div>
      </div>

      {showConfirmModal && (
        <div className="modal-backdrop">
          <div className="modal-card">
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
              <AlertTriangle size={22} color="#7A5833" />
              <h3 style={{ fontSize: '1.15rem', fontWeight: 700, color: '#1B2A26' }}>
                Confirm Final Submission
              </h3>
            </div>
            <p style={{ fontSize: '0.92rem', color: '#68665F', marginBottom: 16 }}>
              You have answered <strong>{answeredCount}</strong> out of{' '}
              <strong>{activeTest.questions.length}</strong> questions. Uploaded handwritten photos
              will now be read and evaluated by AI.
            </p>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
              <button
                className="btn btn-outline"
                onClick={() => setShowConfirmModal(false)}
                disabled={submitting}
              >
                Continue Test
              </button>
              <button
                className="btn btn-primary"
                onClick={handleFinalSubmit}
                disabled={submitting}
              >
                {submitting ? 'Evaluating...' : 'Yes, Submit Test'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
