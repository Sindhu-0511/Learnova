import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Calculator,
  Camera,
  CheckCircle2,
  Eye,
  FileText,
  HelpCircle,
  History,
  Send,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { api } from '../api';
import MathAnswerEditor from './MathAnswerEditor';
import HandwrittenUpload from './HandwrittenUpload';

const QUESTION_TYPES = [
  { id: '', label: 'All Question Types' },
  { id: 'MCQ', label: 'MCQ (1 Mark)' },
  { id: 'fill_blank', label: 'Fill in the Blanks' },
  { id: 'true_false', label: 'True or False' },
  { id: '1_mark', label: 'One-Mark Questions' },
  { id: '2_mark', label: 'Two-Mark Questions' },
  { id: '3_mark', label: 'Three-Mark Questions' },
  { id: '4_mark', label: 'Four-Mark Questions' },
  { id: '5_mark', label: 'Five-Mark Questions' },
  { id: '6_mark', label: 'Six-Mark Questions' },
  { id: '7_mark', label: 'Seven-Mark Questions' },
  { id: '8_mark', label: 'Eight-Mark Questions' },
  { id: '10_mark', label: 'Ten-Mark Questions' },
  { id: '14_mark', label: 'Fourteen-Mark Questions' },
  { id: 'grammar_note', label: 'Grammar Notes / Reference' },
];

const STATUS_BADGE_CLASS = (status) => {
  const s = (status || '').toLowerCase();
  if (s === 'officially verified' || s === 'officially verified answer' || s === 'verified official') return 'badge-green';
  if (s === 'textbook verified' || s === 'multiple-source cross-checked') return 'badge-green';
  if (s === 'teacher/guide verified' || s === 'teacher/guide reference answer' || s === 'verified educational source') return 'badge-blue';
  if (s === 'ai-generated suggested answer' || s === 'ai-generated' || s === 'ai-assisted') return 'badge-amber';
  if (s === 'needs review' || s === 'pending verification') return 'badge-amber';
  return 'badge-red';
};

const QUESTION_CATEGORIES = [
  { id: 'all', label: 'All Categories' },
  { id: 'book_back', label: 'Book-back Questions' },
  { id: 'textbook', label: 'Textbook Questions' },
  { id: 'exercise', label: 'Exercise Questions' },
  { id: 'important', label: 'Important Practice Questions' },
  { id: 'previous_year', label: 'Actual Previous-Year Questions (PYQ)' },
  { id: 'sample_paper', label: 'Model / Sample Paper Questions (SQP)' },
  { id: 'ai_generated', label: 'AI-Generated Practice Questions' },
];

export default function PracticeGenerator({
  initialMode = 'chapter',
  selectedBoard,
  setSelectedBoard,
  selectedStandard,
  setSelectedStandard,
  selectedMedium,
  setSelectedMedium,
  selectedSubject,
  setSelectedSubject,
  datasetVersion,
}) {
  const [practiceTab, setPracticeTab] = useState(initialMode === 'pyq' ? 'pyq' : 'chapter'); // 'chapter' | 'pyq'
  const [syllabus, setSyllabus] = useState(null);
  const [chapterId, setChapterId] = useState('');
  const [questionType, setQuestionType] = useState(initialMode === 'pyq' ? '' : '');
  const [availableMarks, setAvailableMarks] = useState([]);
  const [questionCategory, setQuestionCategory] = useState('all');
  const [difficulty, setDifficulty] = useState('');
  const [examYear, setExamYear] = useState('');
  const [pyqMarks, setPyqMarks] = useState('');
  const [count, setCount] = useState(5);
  const [useAiFallback, setUseAiFallback] = useState(true);

  const [questions, setQuestions] = useState([]);
  const [currentIdx, setCurrentIdx] = useState(0);
  const [answers, setAnswers] = useState({});
  const [evaluations, setEvaluations] = useState(null);
  const [solutions, setSolutions] = useState({}); // qId -> { correct_answer, explanation, showAnswer, showExplanation }

  // PYQ / Sample Paper Bank state
  const [pyqList, setPyqList] = useState([]);
  const [pyqYears, setPyqYears] = useState([]);
  const [pyqOfficialLinks, setPyqOfficialLinks] = useState([]);
  const [bankCategory, setBankCategory] = useState('previous_year'); // 'previous_year' | 'sample_paper'
  const [pyqLoading, setPyqLoading] = useState(false);

  const [loading, setLoading] = useState(false);
  const [evaluating, setEvaluating] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    // Reset stale generated questions whenever board/standard/medium switches
    setQuestions([]);
    setEvaluations(null);
    setSolutions({});
    setAnswers({});
    setCurrentIdx(0);
    setPyqList([]);
    api
      .getSyllabus(selectedBoard, selectedStandard, selectedMedium)
      .then((data) => {
        if (!active) return;
        setSyllabus(data);
        const allSubjs = data.subjects || [];
        const match = allSubjs.find((s) => s.subject === selectedSubject);
        const target =
          match ||
          allSubjs.find((s) => s.question_count > 0) ||
          allSubjs.find((s) => s.chapters?.length > 0) ||
          allSubjs[0];
        if (target) {
          setSelectedSubject(target.subject);
          const chs = target.chapters || [];
          const firstWithQ = chs.find((c) => (c.question_count || 0) > 0) || chs[0];
          setChapterId(firstWithQ ? String(firstWithQ.id) : '');
        } else {
          setChapterId('');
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
    if (practiceTab === 'pyq') {
      // PYQ booklets span the whole subject rather than one textbook chapter!
      setChapterId('');
      return;
    }
    const item = (syllabus.subjects || []).find((s) => s.subject === selectedSubject);
    const chs = item?.chapters || [];
    const firstWithQ = chs.find((c) => (c.question_count || 0) > 0) || chs[0];
    setChapterId(firstWithQ ? String(firstWithQ.id) : '');
  }, [selectedSubject, syllabus, practiceTab]);

  const subjectItems = syllabus?.subjects || [];
  const activeSubjectItem = subjectItems.find((s) => s.subject === selectedSubject);
  const chapters = activeSubjectItem?.chapters || [];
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

  const handleGenerate = async () => {
    if (!selectedSubject || !chapterId) {
      setError('Please select a subject and chapter from the textbook library.');
      return;
    }
    setLoading(true);
    setError('');
    setEvaluations(null);
    setSolutions({});
    setAnswers({});
    setCurrentIdx(0);
    try {
      const data = await api.generateQuestions({
        board: selectedBoard,
        standard: selectedStandard,
        medium: selectedMedium,
        subject: selectedSubject,
        chapter_id: Number(chapterId),
        question_type: questionType || null,
        question_category: questionCategory,
        difficulty: difficulty || null,
        exam_year: practiceTab === 'pyq' ? (examYear || null) : null,
        count: Number(count),
        use_ai_rag_fallback: useAiFallback,
      });
      setQuestions(data.questions || []);
      if (!data.questions?.length) {
        setError('No matching individual questions found for these filters.');
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleLoadPyqs = async (catOverride = null) => {
    const activeCat = catOverride || bankCategory;
    setPyqLoading(true);
    setError('');
    try {
      const data = await api.getPreviousYearQuestions(
        selectedBoard,
        selectedStandard,
        selectedMedium,
        selectedSubject,
        chapterId,
        examYear,
        questionType,
        pyqMarks,
        activeCat
      );
      setPyqList(data.questions || []);
      setPyqYears(data.available_years || []);
      setAvailableMarks(data.available_marks || []);
      setPyqOfficialLinks(data.official_paper_links || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setPyqLoading(false);
    }
  };

  const toggleSolutionField = async (qId, field) => {
    const existing = solutions[qId];
    if (existing) {
      setSolutions((prev) => ({
        ...prev,
        [qId]: { ...existing, [field]: !existing[field] },
      }));
      return;
    }
    try {
      const sol = await api.getQuestionSolution(qId);
      setSolutions((prev) => ({
        ...prev,
        [qId]: {
          ...sol,
          showAnswer: field === 'showAnswer',
          showExplanation: field === 'showExplanation',
        },
      }));
    } catch (err) {
      setError(err.message);
    }
  };

  const handleEvaluate = async () => {
    if (!questions.length) return;
    setEvaluating(true);
    setError('');
    try {
      const payload = {
        board: selectedBoard,
        standard: selectedStandard,
        medium: selectedMedium,
        subject: selectedSubject,
        chapter_id: Number(chapterId),
        answers: questions.map((q) => {
          const st = getAnswerState(q.id);
          return {
            question_id: q.id,
            student_answer: st.text || '',
            answer_format: q.question_type === 'MCQ' ? 'text' : st.mode,
            image_ids: st.mode === 'handwritten_image' ? st.images.map((i) => i.id) : [],
          };
        }),
      };
      const res = await api.evaluatePractice(payload);
      setEvaluations(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setEvaluating(false);
    }
  };

  const evalMap = evaluations
    ? Object.fromEntries(evaluations.map((e) => [e.question_id, e]))
    : {};

  const currentQ = questions[currentIdx];

  return (
    <div className="ln-page-enter" style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div
        className="ln-practice-hero"
        style={
          practiceTab === 'pyq'
            ? { background: 'linear-gradient(130deg, #552C20 0%, #854534 65%, #A65D45 100%)', boxShadow: '0 14px 28px -12px rgba(85,44,32,0.3)' }
            : undefined
        }
      >
        <div>
          <div style={{ fontSize: '0.72rem', fontWeight: 800, textTransform: 'uppercase', letterSpacing: '0.08em', opacity: 0.9 }}>
            {practiceTab === 'pyq' ? 'TN DGE Public Exam Archive' : 'Study-Focused Practice Studio'}
          </div>
          <h2 style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: '1.46rem', fontWeight: 900, marginTop: 4 }}>
            <BookOpen size={22} />{' '}
            {practiceTab === 'pyq' ? 'Previous Public Examination Archive (2024–2026)' : 'Chapter Practice Desk'}
          </h2>
          <p style={{ fontSize: '0.88rem', opacity: 0.92, marginTop: 4 }}>
            {selectedBoard} • {selectedStandard} • {selectedMedium} Medium — verified answers, textbook references &amp; step-by-step explanations.
          </p>
        </div>
        <div className="answer-mode-tabs" style={{ marginBottom: 0, background: 'rgba(255,255,255,0.16)', border: '1px solid rgba(255,255,255,0.3)', padding: 4 }}>
          <button
            type="button"
            className={`answer-mode-tab ${practiceTab === 'chapter' ? 'active' : ''}`}
            style={practiceTab === 'chapter' ? { background: '#fff', color: '#263B35' } : { color: '#fff' }}
            onClick={() => {
              setPracticeTab('chapter');
              setExamYear('');
              setError('');
            }}
          >
            <BookOpen size={14} /> Chapter Practice
          </button>
          <button
            type="button"
            className={`answer-mode-tab ${practiceTab === 'pyq' ? 'active' : ''}`}
            style={practiceTab === 'pyq' ? { background: '#fff', color: '#c2410c' } : { color: '#fff' }}
            onClick={() => {
              setPracticeTab('pyq');
              setChapterId('');
              setQuestionType('');
              setError('');
            }}
          >
            <History size={14} /> Previous-Year Question Bank
          </button>
        </div>
      </div>

      {/* Distinct Colour-Coded Category Ribbon Pills */}
      {practiceTab === 'chapter' && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          {[
            { id: 'all', label: 'All Categories', cls: 'ln-cat-textbook' },
            { id: 'book_back', label: 'Book-Back', cls: 'ln-cat-book_back' },
            { id: 'textbook', label: 'Textbook', cls: 'ln-cat-textbook' },
            { id: 'exercise', label: 'Exercise', cls: 'ln-cat-exercise' },
            { id: 'important', label: 'Important', cls: 'ln-cat-important' },
            { id: 'previous_year', label: 'Previous-Year (PYQ)', cls: 'ln-cat-previous_year' },
            { id: 'sample_paper', label: 'Sample Paper', cls: 'ln-cat-sample_paper' },
          ].map((cat) => {
            const active = questionCategory === cat.id;
            return (
              <button
                key={cat.id}
                type="button"
                className={`ln-cat-pill ${cat.cls}`}
                style={{
                  cursor: 'pointer',
                  padding: '6px 14px',
                  boxShadow: active ? '0 0 0 2px #263B35, 0 6px 14px rgba(82,107,80,0.2)' : 'none',
                  transform: active ? 'translateY(-1px)' : 'none',
                  transition: 'all 0.2s ease',
                }}
                onClick={() => setQuestionCategory(cat.id)}
              >
                {cat.label}
              </button>
            );
          })}
        </div>
      )}

      <div className="ln-glass-card">
        {error && <div className="alert alert-error">{error}</div>}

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
              value={selectedSubject}
              onChange={(e) => setSelectedSubject(e.target.value)}
            >
              {subjectItems.length === 0 && <option value="">Loading subjects...</option>}
              {subjectItems.map((s) => (
                <option key={s.subject} value={s.subject}>
                  {s.subject} ({s.chapter_count} ch • {s.question_count} Qs)
                </option>
              ))}
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Chapter</label>
            <select
              className="select"
              value={chapterId}
              onChange={(e) => setChapterId(e.target.value)}
            >
              {practiceTab === 'pyq' && <option value="">All Chapters / Full Subject Papers</option>}
              {practiceTab !== 'pyq' && chapters.length === 0 && (
                <option value="">No chapters imported yet for {selectedSubject}</option>
              )}
              {chapters.map((ch) => (
                <option key={ch.id} value={ch.id}>
                  Ch {ch.chapter_number}: {ch.chapter_name} ({ch.question_count ?? 0} Qs)
                </option>
              ))}
            </select>
          </div>

          {practiceTab === 'chapter' && (
            <>
              <div className="form-group">
                <label className="form-label">Category</label>
                <select
                  className="select"
                  value={questionCategory}
                  onChange={(e) => setQuestionCategory(e.target.value)}
                >
                  {QUESTION_CATEGORIES.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="form-group">
                <label className="form-label">Difficulty</label>
                <select
                  className="select"
                  value={difficulty}
                  onChange={(e) => setDifficulty(e.target.value)}
                >
                  <option value="">All Levels</option>
                  <option value="easy">Easy</option>
                  <option value="medium">Medium</option>
                  <option value="hard">Hard</option>
                </select>
              </div>
            </>
          )}

          <div className="form-group">
            <label className="form-label">Question Type</label>
            <select
              className="select"
              value={questionType}
              onChange={(e) => setQuestionType(e.target.value)}
            >
              {QUESTION_TYPES.map((qt) => (
                <option key={qt.id} value={qt.id}>
                  {qt.label}
                </option>
              ))}
            </select>
          </div>

          {practiceTab === 'pyq' && (
            <>
              <div className="form-group">
                <label className="form-label">Examination Year</label>
                <input
                  className="input"
                  placeholder="All years (blank = all)"
                  value={examYear}
                  onChange={(e) => setExamYear(e.target.value)}
                />
              </div>
              <div className="form-group">
                <label className="form-label">Marks Filter</label>
                <select
                  className="select"
                  value={pyqMarks}
                  onChange={(e) => {
                    const val = e.target.value;
                    setPyqMarks(val);
                    if (val) setQuestionType('');
                  }}
                >
                  <option value="">All Marks</option>
                  {['1', '2', '3', '4', '5', '6', '7', '8', '10', '14'].map((mk) => (
                    <option key={mk} value={mk}>
                      {mk} {mk === '1' ? 'Mark' : 'Marks'}
                      {availableMarks.length > 0 && !availableMarks.includes(Number(mk)) ? ' (none in paper)' : ''}
                    </option>
                  ))}
                </select>
              </div>
            </>
          )}

          {practiceTab === 'chapter' && (
            <div className="form-group">
              <label className="form-label">Number of Questions</label>
              <input
                type="number"
                className="input"
                min={1}
                max={25}
                value={count}
                onChange={(e) => setCount(e.target.value)}
              />
            </div>
          )}
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 12,
            marginTop: 18,
          }}
        >
          {practiceTab === 'chapter' ? (
            <>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.86rem', color: '#68665F' }}>
                <input
                  type="checkbox"
                  checked={useAiFallback}
                  onChange={(e) => setUseAiFallback(e.target.checked)}
                />
                <span>
                  Allow AI-RAG generation from textbook content when PDF has fewer questions (labeled separately)
                </span>
              </label>

              <button
                className="btn btn-primary"
                onClick={handleGenerate}
                disabled={loading || !chapterId}
              >
                <Sparkles size={16} />
                {loading ? 'Retrieving Questions...' : 'Generate Questions'}
              </button>
            </>
          ) : (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <button
                type="button"
                className={`btn btn-sm ${bankCategory === 'previous_year' ? 'btn-primary' : 'btn-outline'}`}
                onClick={() => {
                  setBankCategory('previous_year');
                  handleLoadPyqs('previous_year');
                }}
              >
                Actual Board PYQs
              </button>
              <button
                type="button"
                className={`btn btn-sm ${bankCategory === 'sample_paper' ? 'btn-primary' : 'btn-outline'}`}
                onClick={() => {
                  setBankCategory('sample_paper');
                  handleLoadPyqs('sample_paper');
                }}
              >
                Sample / Model Papers (SQP)
              </button>
              <button
                className="btn btn-primary"
                onClick={() => handleLoadPyqs()}
                disabled={pyqLoading}
              >
                <History size={16} />
                {pyqLoading ? 'Searching...' : bankCategory === 'sample_paper' ? 'Search Sample Papers' : 'Search Previous-Year Questions'}
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Chapter Practice: One Question at a Time */}
      {practiceTab === 'chapter' && currentQ && (
        <div className="question-card">
          <div className="question-header">
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-blue">
                Question {currentIdx + 1} of {questions.length}
              </span>
              <span className="badge badge-blue">
                {currentQ.marks} Mark{currentQ.marks > 1 ? 's' : ''}
              </span>
              <span className="badge badge-blue">{currentQ.topic || 'General'}</span>
              <span className="badge badge-blue">Page {currentQ.page_number || 1}</span>
              <span
                className={`badge ${
                  currentQ.question_category === 'ai_generated' || currentQ.source_type === 'ai_rag_generated'
                    ? 'badge-amber'
                    : currentQ.question_category === 'previous_year'
                    ? 'badge-green'
                    : 'badge-blue'
                }`}
              >
                {currentQ.question_category === 'ai_generated' || currentQ.source_type === 'ai_rag_generated'
                  ? 'AI-Generated Practice'
                  : currentQ.question_category === 'previous_year'
                  ? `Official PYQ${currentQ.exam_year ? ` (${currentQ.exam_year})` : ''}`
                  : currentQ.question_category === 'sample_paper'
                  ? `Sample Paper (SQP)${currentQ.exam_year ? ` ${currentQ.exam_year}` : ''}`
                  : currentQ.question_category === 'book_back'
                  ? 'Book-back Question'
                  : currentQ.question_category === 'exercise'
                  ? 'Textbook Exercise'
                  : currentQ.question_category === 'important'
                  ? 'Important Practice'
                  : 'Textbook Question'}
              </span>
            </div>

            {evalMap[currentQ.id] && (
              <span className={`badge ${evalMap[currentQ.id].is_correct ? 'badge-green' : 'badge-red'}`}>
                {evalMap[currentQ.id].is_correct ? <CheckCircle2 size={14} /> : <XCircle size={14} />}
                {evalMap[currentQ.id].marks_awarded} / {evalMap[currentQ.id].max_marks} Marks
              </span>
            )}
          </div>

          {currentQ.encoding_status === 'needs_review' && (
            <div className="alert alert-error" style={{ marginBottom: 12, fontSize: '0.86rem' }}>
              <AlertTriangle size={16} />
              <span>
                <strong>Requires Encoding Review:</strong> This extracted question could not be validated cleanly
                {currentQ.source_pdf ? ` (Source: ${currentQ.source_pdf}, Page ${currentQ.page_number})` : ''}.
                {currentQ.extraction_issues ? ` — ${currentQ.extraction_issues}` : ''}
              </span>
            </div>
          )}

          <p style={{ fontSize: '1.06rem', fontWeight: 600, color: '#292B29', marginBottom: 14, lineHeight: 1.7 }}>
            {currentQ.question_text}
          </p>

          {currentQ.question_type === 'MCQ' && currentQ.options && Object.keys(currentQ.options).length >= 2 ? (
            <div className="mcq-options">
              {Object.entries(currentQ.options).map(([key, text]) => {
                const selected = getAnswerState(currentQ.id).text === key;
                return (
                  <div
                    key={key}
                    className={`mcq-option ${selected ? 'selected' : ''}`}
                    onClick={() => !evaluations && updateAnswerState(currentQ.id, { text: key, mode: 'text' })}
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
                value={getAnswerState(currentQ.id).text}
                disabled={Boolean(evaluations)}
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
                value={getAnswerState(currentQ.id).text}
                disabled={Boolean(evaluations)}
                onChange={(e) => updateAnswerState(currentQ.id, { text: e.target.value, mode: 'text' })}
              />
            </div>
          ) : currentQ.question_type === 'true_false' ? (
            <div style={{ display: 'flex', gap: 12, marginTop: 10 }}>
              {['True', 'False'].map((opt) => (
                <button
                  key={opt}
                  type="button"
                  className={`btn ${getAnswerState(currentQ.id).text === opt ? 'btn-primary' : 'btn-outline'}`}
                  disabled={Boolean(evaluations)}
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
                  className={`answer-mode-tab ${getAnswerState(currentQ.id).mode === 'text' ? 'active' : ''}`}
                  onClick={() => updateAnswerState(currentQ.id, { mode: 'text' })}
                >
                  <FileText size={14} /> Type Answer
                </button>
                <button
                  type="button"
                  className={`answer-mode-tab ${getAnswerState(currentQ.id).mode === 'math_latex' ? 'active' : ''}`}
                  onClick={() => updateAnswerState(currentQ.id, { mode: 'math_latex' })}
                >
                  <Calculator size={14} /> Math Equation Editor
                </button>
                <button
                  type="button"
                  className={`answer-mode-tab ${
                    getAnswerState(currentQ.id).mode === 'handwritten_image' ? 'active' : ''
                  }`}
                  onClick={() => updateAnswerState(currentQ.id, { mode: 'handwritten_image' })}
                >
                  <Camera size={14} /> Upload Handwritten Photo
                </button>
              </div>

              {getAnswerState(currentQ.id).mode === 'text' && (
                <textarea
                  className="textarea"
                  placeholder="Write your textbook-based answer here..."
                  value={getAnswerState(currentQ.id).text}
                  disabled={Boolean(evaluations)}
                  onChange={(e) => updateAnswerState(currentQ.id, { text: e.target.value })}
                />
              )}

              {getAnswerState(currentQ.id).mode === 'math_latex' && (
                <MathAnswerEditor
                  value={getAnswerState(currentQ.id).text}
                  disabled={Boolean(evaluations)}
                  onChange={(val) => updateAnswerState(currentQ.id, { text: val })}
                />
              )}

              {getAnswerState(currentQ.id).mode === 'handwritten_image' && (
                <HandwrittenUpload
                  uploadedImages={getAnswerState(currentQ.id).images}
                  disabled={Boolean(evaluations)}
                  onImagesChange={(imgs) => updateAnswerState(currentQ.id, { images: imgs })}
                />
              )}
            </div>
          )}

          {/* View Answer & Show Explanation Buttons */}
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 14 }}>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => toggleSolutionField(currentQ.id, 'showAnswer')}
            >
              <Eye size={14} /> View Answer
            </button>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => toggleSolutionField(currentQ.id, 'showExplanation')}
            >
              <HelpCircle size={14} /> Show Explanation
            </button>
          </div>

          {solutions[currentQ.id]?.showAnswer && (
            <div
              className={`alert ${
                solutions[currentQ.id].verification_status === 'Unverified' ||
                !solutions[currentQ.id].correct_answer ||
                solutions[currentQ.id].correct_answer === 'Answer not verified yet.'
                  ? 'alert-info'
                  : 'alert-success'
              }`}
              style={{ marginTop: 12, marginBottom: 0, flexDirection: 'column', alignItems: 'flex-start', gap: 6 }}
            >
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <strong>
                  {!solutions[currentQ.id].correct_answer ||
                  solutions[currentQ.id].verification_status === 'Answer unavailable' ||
                  solutions[currentQ.id].verification_status === 'Unverified' ||
                  solutions[currentQ.id].correct_answer === 'Answer not verified yet.'
                    ? 'Answer Status:'
                    : 'Correct Answer:'}
                </strong>
                <span>
                  {solutions[currentQ.id].correct_answer &&
                  solutions[currentQ.id].verification_status !== 'Answer unavailable' &&
                  solutions[currentQ.id].correct_answer !== 'Answer not verified yet.'
                    ? `${solutions[currentQ.id].correct_answer}${
                        solutions[currentQ.id].correct_option_text
                          ? `) ${solutions[currentQ.id].correct_option_text}`
                          : ''
                      }`
                    : 'Answer unavailable'}
                </span>
                <span className={`badge ${STATUS_BADGE_CLASS(solutions[currentQ.id].verification_status)}`}>
                  {solutions[currentQ.id].verification_status || 'Answer unavailable'}
                </span>
                {solutions[currentQ.id].exam_year && (
                  <span className="badge badge-amber">
                    Exam Year: {solutions[currentQ.id].exam_year}
                  </span>
                )}
              </div>
              {solutions[currentQ.id].answer_source_url && (
                <div style={{ width: '100%', fontSize: '0.8rem', marginTop: 4, display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <div style={{ color: '#292B29', fontWeight: 600 }}>
                    {solutions[currentQ.id].textbook_name ? `Textbook: ${solutions[currentQ.id].textbook_name}` : solutions[currentQ.id].source_pdf ? `Source: ${solutions[currentQ.id].source_pdf}` : ''}
                    {solutions[currentQ.id].chapter_name ? ` • Ch ${solutions[currentQ.id].chapter_number || ''}: ${solutions[currentQ.id].chapter_name}` : ''}
                    {solutions[currentQ.id].source_page ? ` • Page ${solutions[currentQ.id].source_page}` : ''}
                  </div>
                  {solutions[currentQ.id].source_excerpt && (
                    <blockquote
                      style={{
                        margin: '2px 0',
                        padding: '8px 12px',
                        borderLeft: '3px solid #263B35',
                        background: 'rgba(255,255,255,0.85)',
                        borderRadius: '0 8px 8px 0',
                        color: '#292B29',
                        fontSize: '0.82rem',
                        lineHeight: 1.55,
                      }}
                    >
                      “{solutions[currentQ.id].source_excerpt}”
                    </blockquote>
                  )}
                  <a
                    href={solutions[currentQ.id].answer_source_url}
                    target="_blank"
                    rel="noreferrer"
                    style={{ color: '#263B35', fontWeight: 700, textDecoration: 'underline' }}
                  >
                    {solutions[currentQ.id].source_page
                      ? `Open PDF directly at Page ${solutions[currentQ.id].source_page} (${solutions[currentQ.id].textbook_name || solutions[currentQ.id].source_pdf || 'Source'})`
                      : `Open Source PDF (${solutions[currentQ.id].textbook_name || solutions[currentQ.id].source_pdf || 'Source'})`}
                  </a>
                </div>
              )}
              {!solutions[currentQ.id].answer_source_url && solutions[currentQ.id].source_excerpt && (
                <blockquote
                  style={{
                    margin: '4px 0 0',
                    padding: '8px 12px',
                    borderLeft: '3px solid #263B35',
                    background: 'rgba(255,255,255,0.85)',
                    borderRadius: '0 8px 8px 0',
                    color: '#292B29',
                    fontSize: '0.82rem',
                    lineHeight: 1.55,
                  }}
                >
                  “{solutions[currentQ.id].source_excerpt}”
                </blockquote>
              )}
            </div>
          )}

          {solutions[currentQ.id]?.showExplanation && (
            <div className="alert alert-info" style={{ marginTop: 10, marginBottom: 0 }}>
              <div style={{ width: '100%' }}>
                <strong>Explanation:</strong>{' '}
                <span style={{ whiteSpace: 'pre-line' }}>{solutions[currentQ.id].explanation}</span>
                {solutions[currentQ.id].source_excerpt && (
                  <blockquote
                    style={{
                      margin: '8px 0 4px',
                      padding: '8px 12px',
                      borderLeft: '3px solid #263B35',
                      background: 'rgba(255,255,255,0.8)',
                      borderRadius: '0 8px 8px 0',
                      color: '#263B35',
                      fontSize: '0.82rem',
                      lineHeight: 1.55,
                    }}
                  >
                    <strong>Supporting Excerpt:</strong> “{solutions[currentQ.id].source_excerpt}”
                  </blockquote>
                )}
                <div style={{ fontSize: '0.8rem', marginTop: 6, color: '#292B29' }}>
                  {solutions[currentQ.id].textbook_name && (
                    <span>Textbook: <strong>{solutions[currentQ.id].textbook_name}</strong> • </span>
                  )}
                  {solutions[currentQ.id].chapter_name && (
                    <span>Chapter {solutions[currentQ.id].chapter_number || ''}: {solutions[currentQ.id].chapter_name} • </span>
                  )}
                  {solutions[currentQ.id].source_page ? (
                    <span>Page <strong>{solutions[currentQ.id].source_page}</strong></span>
                  ) : solutions[currentQ.id].source_pdf ? (
                    <span>Source: {solutions[currentQ.id].source_pdf} (Page {solutions[currentQ.id].page_number})</span>
                  ) : null}
                </div>
              </div>
            </div>
          )}

          {evalMap[currentQ.id] && (
            <div
              style={{
                marginTop: 16,
                padding: 16,
                borderRadius: 12,
                background: '#F7F5EF',
                border: '1px solid #E1DDD2',
              }}
            >
              {evalMap[currentQ.id].needs_clarification &&
                evalMap[currentQ.id].answer_format === 'handwritten_image' &&
                !['MCQ', 'fill_blank', 'true_false'].includes(currentQ.question_type) && (
                <div className="alert alert-error" style={{ marginBottom: 10 }}>
                  <AlertTriangle size={16} />
                  <span>Clarification needed: Please upload a clearer photo of your answer.</span>
                </div>
              )}
              <div style={{ fontWeight: 700, color: '#1B2A26', marginBottom: 6 }}>
                Evaluation Feedback ({evalMap[currentQ.id].evaluation_method})
              </div>
              {evalMap[currentQ.id].extracted_handwriting_text && (
                <div style={{ fontSize: '0.86rem', color: '#263B35', marginBottom: 8 }}>
                  <strong>Recognized Handwriting:</strong> {evalMap[currentQ.id].extracted_handwriting_text}
                </div>
              )}
              <p style={{ fontSize: '0.9rem', color: '#292B29', marginBottom: 8 }}>
                {evalMap[currentQ.id].feedback}
              </p>
              <div style={{ fontSize: '0.88rem', marginBottom: 6 }}>
                <strong>Expected Answer:</strong> {evalMap[currentQ.id].correct_answer}
              </div>
              <div style={{ fontSize: '0.88rem', color: '#68665F', marginBottom: 6 }}>
                <strong>Explanation:</strong> {evalMap[currentQ.id].explanation}
              </div>
            </div>
          )}

          {/* Previous / Next / Submit */}
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: 10,
              marginTop: 20,
              paddingTop: 16,
              borderTop: '1px solid #E1DDD2',
            }}
          >
            <div style={{ display: 'flex', gap: 8 }}>
              <button
                type="button"
                className="btn btn-outline"
                disabled={currentIdx === 0}
                onClick={() => setCurrentIdx((i) => i - 1)}
              >
                <ArrowLeft size={16} /> Previous
              </button>
              <button
                type="button"
                className="btn btn-outline"
                disabled={currentIdx === questions.length - 1}
                onClick={() => setCurrentIdx((i) => i + 1)}
              >
                Next <ArrowRight size={16} />
              </button>
            </div>

            {!evaluations && (
              <button
                className="btn btn-primary"
                onClick={handleEvaluate}
                disabled={evaluating}
              >
                <Send size={16} />
                {evaluating ? 'Evaluating Answers...' : 'Submit All Answers for Correction'}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Previous-Year Question Bank Results */}
      {practiceTab === 'pyq' && (
        <div className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
            <h3 className="card-title" style={{ marginBottom: 0 }}>
              {bankCategory === 'sample_paper'
                ? `Official Sample / Model Paper Questions (${pyqList.length})`
                : `Verified Actual Previous-Year Questions (${pyqList.length})`}
            </h3>
            {pyqYears.length > 0 && (
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {pyqYears.map((yr) => (
                  <button
                    key={yr}
                    className={`btn btn-sm ${examYear === yr ? 'btn-primary' : 'btn-outline'}`}
                    onClick={() => setExamYear(yr === examYear ? '' : yr)}
                  >
                    {yr}
                  </button>
                ))}
              </div>
            )}
          </div>

          {pyqList.length === 0 ? (
            <div className="alert alert-info">
              No {pyqMarks ? `${pyqMarks}-mark ` : ''}{bankCategory === 'sample_paper' ? 'sample paper' : 'previous-year'} questions found for{' '}
              <strong>{selectedStandard} • {selectedMedium} • {selectedSubject || 'All Subjects'}{examYear ? ` • ${examYear}` : ''}</strong>.
              {pyqMarks && availableMarks.length > 0
                ? ` This paper contains questions with marks: ${availableMarks.join(', ')}.`
                : ' Try selecting All Chapters / Full Subject Papers or clearing Question Type / Marks filters.'}
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {pyqList.map((q, idx) => (
                <div key={q.id} className="question-card" style={{ marginBottom: 0 }}>
                  <div className="question-header">
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      <span className="badge badge-blue">Q{q.question_number || idx + 1}</span>
                      <span className="badge badge-blue">{q.marks} Mark(s)</span>
                      <span className="badge" style={{ background: '#EEEAE0', color: '#292B29' }}>{q.question_type}</span>
                      {q.exam_year && <span className="badge badge-amber">Exam Year: {q.exam_year}</span>}
                      <span className="badge badge-green">{q.chapter_name || 'General / Full Subject'}</span>
                      {q.encoding_status === 'needs_review' && (
                        <span className="badge badge-red">Needs Review</span>
                      )}
                      {q.verification_status && q.encoding_status !== 'needs_review' && (
                        <span className={`badge ${STATUS_BADGE_CLASS(q.verification_status)}`}>
                          {q.verification_status}
                        </span>
                      )}
                    </div>
                  </div>
                  {q.encoding_status === 'needs_review' && (
                    <div className="alert alert-error" style={{ marginBottom: 8, fontSize: '0.82rem', padding: '8px 12px' }}>
                      <AlertTriangle size={14} />
                      <span>
                        Text extraction flagged for review ({q.source_pdf || 'source PDF'}, p.{q.page_number}).
                        {q.extraction_issues ? ` ${q.extraction_issues}` : ''}
                      </span>
                    </div>
                  )}
                  <p style={{ fontWeight: 600, marginBottom: 8, lineHeight: 1.7 }}>{q.question_text}</p>
                  {q.question_type === 'MCQ' && q.options && Object.keys(q.options).length > 0 && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginBottom: 10, fontSize: '0.86rem', color: '#292B29' }}>
                      {Object.entries(q.options).map(([k, v]) => {
                        const isCorrectOpt = q.correct_answer && q.correct_answer.toUpperCase() === k && q.verification_status !== 'Answer unavailable' && q.verification_status !== 'Unverified';
                        return (
                          <div
                            key={k}
                            style={{
                              padding: '5px 10px',
                              borderRadius: 8,
                              background: isCorrectOpt ? '#EAF0EC' : '#F7F5EF',
                              border: isCorrectOpt ? '1px solid #94ABA0' : '1px solid #E1DDD2',
                              fontWeight: isCorrectOpt ? 700 : 400,
                              color: isCorrectOpt ? '#1B2A26' : '#292B29',
                            }}
                          >
                            <strong>{k}.</strong> {v}
                          </div>
                        );
                      })}
                    </div>
                  )}
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      onClick={() => toggleSolutionField(q.id, 'showAnswer')}
                    >
                      <Eye size={14} /> {solutions[q.id]?.showAnswer ? 'Hide Answer' : 'View Answer'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      onClick={() => toggleSolutionField(q.id, 'showExplanation')}
                    >
                      <HelpCircle size={14} /> {solutions[q.id]?.showExplanation ? 'Hide Explanation' : 'Show Explanation'}
                    </button>
                  </div>
                  {(solutions[q.id]?.showAnswer || (q.correct_answer && q.verification_status !== 'Answer unavailable' && q.verification_status !== 'Unverified')) && (
                    <div
                      style={{
                        fontSize: '0.89rem',
                        color: q.correct_answer && q.verification_status !== 'Answer unavailable' && q.verification_status !== 'Unverified' ? '#1B2A26' : '#7A5833',
                        background: q.correct_answer && q.verification_status !== 'Answer unavailable' && q.verification_status !== 'Unverified' ? '#EAF0EC' : '#F5EFE3',
                        border: q.correct_answer && q.verification_status !== 'Answer unavailable' && q.verification_status !== 'Unverified' ? '1px solid #BAC9C1' : '1px solid #DECBB0',
                        borderRadius: 10,
                        padding: '9px 12px',
                        marginBottom: 8,
                        whiteSpace: 'pre-line',
                      }}
                    >
                      <strong>
                        {q.correct_answer && q.verification_status !== 'Answer unavailable' && q.verification_status !== 'Unverified'
                          ? `Correct Answer (${q.verification_status}):`
                          : 'Answer Status:'}
                      </strong>{' '}
                      {q.correct_answer && q.verification_status !== 'Answer unavailable' && q.verification_status !== 'Unverified'
                        ? `${q.correct_answer}${q.correct_option_text ? ` — ${q.correct_option_text}` : ''}`
                        : (solutions[q.id]?.correct_answer || 'Answer unavailable')}
                    </div>
                  )}
                  {(solutions[q.id]?.showExplanation || q.source_excerpt) && (
                    <div style={{ fontSize: '0.86rem', color: '#292B29', background: '#F7F5EF', border: '1px solid #E1DDD2', borderRadius: 10, padding: '9px 12px' }}>
                      {solutions[q.id]?.showExplanation && (
                        <div style={{ marginBottom: 6, whiteSpace: 'pre-line' }}>
                          <strong>Explanation:</strong> {solutions[q.id]?.explanation || q.explanation || 'No explanation available yet.'}
                        </div>
                      )}
                      {(solutions[q.id]?.source_excerpt || q.source_excerpt) && (
                        <blockquote
                          style={{
                            margin: '6px 0',
                            padding: '7px 10px',
                            borderLeft: '3px solid #263B35',
                            background: '#ffffff',
                            borderRadius: '0 8px 8px 0',
                            fontSize: '0.82rem',
                            color: '#292B29',
                          }}
                        >
                          <strong>Textbook Excerpt:</strong> “{solutions[q.id]?.source_excerpt || q.source_excerpt}”
                        </blockquote>
                      )}
                      <div style={{ fontSize: '0.78rem', color: '#68665F', marginTop: 4 }}>
                        {(solutions[q.id]?.textbook_name || q.textbook_name) && (
                          <span>Textbook: <strong>{solutions[q.id]?.textbook_name || q.textbook_name}</strong> • </span>
                        )}
                        {(solutions[q.id]?.chapter_name || q.chapter_name) && (
                          <span>Ch {solutions[q.id]?.chapter_number || q.chapter_number || ''}: {solutions[q.id]?.chapter_name || q.chapter_name} • </span>
                        )}
                        {(solutions[q.id]?.source_page || q.source_page) && (
                          <span>Page <strong>{solutions[q.id]?.source_page || q.source_page}</strong></span>
                        )}
                      </div>
                      {(solutions[q.id]?.answer_source_url || q.source_url) && (
                        <div style={{ marginTop: 5 }}>
                          <a
                            href={solutions[q.id]?.answer_source_url || q.source_url}
                            target="_blank"
                            rel="noreferrer"
                            style={{ color: '#263B35', fontWeight: 700, fontSize: '0.8rem', textDecoration: 'underline' }}
                          >
                            {(solutions[q.id]?.source_page || q.source_page)
                              ? `Open PDF directly at Page ${solutions[q.id]?.source_page || q.source_page} (${solutions[q.id]?.textbook_name || q.textbook_name || q.source_pdf || 'Source'})`
                              : `Open Source PDF (${solutions[q.id]?.textbook_name || q.textbook_name || q.source_pdf || 'Source'})`}
                          </a>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
          {pyqOfficialLinks.length > 0 && (
            <div style={{ marginTop: 16, paddingTop: 12, borderTop: '1px solid #E1DDD2' }}>
              <div className="form-label" style={{ marginBottom: 6 }}>
                Official Source Links ({selectedBoard} • {selectedStandard} • {selectedSubject || 'All'})
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {pyqOfficialLinks.slice(0, 8).map((lk, idx) => (
                  <a
                    key={idx}
                    href={lk.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-outline btn-sm"
                    style={{ textDecoration: 'none' }}
                  >
                    {lk.title.slice(0, 48)} ({lk.source_domain})
                  </a>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
