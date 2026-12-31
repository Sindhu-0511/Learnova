import { useState } from 'react';
import {
  ArrowRight,
  Award,
  BookMarked,
  BookOpen,
  Camera,
  CheckCircle2,
  ClipboardCheck,
  GraduationCap,
  Library,
  ShieldCheck,
  Sparkles,
  Trophy,
  X,
} from 'lucide-react';
import { api, setAuthSession } from '../api';

export default function LandingPage({ onEnterWorkspace, onAuthSuccess, authRole = '', currentUser = null }) {
  const [authModal, setAuthModal] = useState(null); // 'student-login' | 'student-register' | 'admin-login'
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [board, setBoard] = useState('Tamil Nadu State Board');
  const [standard, setStandard] = useState('12th');
  const [medium, setMedium] = useState('English');
  const [academicGroup, setAcademicGroup] = useState('');
  const [username, setUsername] = useState('admin');

  const openModal = (type) => {
    setError('');
    setAuthModal(type);
  };

  const handleStudentRegister = async (e) => {
    e.preventDefault();
    setLoading(true);
    setError('');
    try {
      const res = await api.registerStudent({
        name,
        email,
        password,
        board,
        standard,
        medium,
        academic_group: academicGroup || null,
      });
      setAuthSession(res.access_token, 'student');
      setAuthModal(null);
      onAuthSuccess({ role: 'student', student: res.student });
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleStudentLogin = async (e) => {
    e.preventDefault();
    setLoading(true);
    setError('');
    try {
      const res = await api.loginStudent({ email, password });
      setAuthSession(res.access_token, 'student');
      setAuthModal(null);
      onAuthSuccess({ role: 'student', student: res.student });
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleAdminLogin = async (e) => {
    e.preventDefault();
    setLoading(true);
    setError('');
    try {
      const res = await api.loginAdmin({ username, password });
      setAuthSession(res.access_token, 'admin');
      setAuthModal(null);
      onAuthSuccess({ role: 'admin', admin: res.admin });
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const featureCards = [
    {
      title: 'Digital Textbook Library',
      desc: 'Open real downloaded official textbooks (Vol I & II) with chapter jump, zoom, fullscreen & source provenance.',
      icon: Library,
      color: 'linear-gradient(135deg, #2563eb, #7c3aed)',
      tab: 'library',
    },
    {
      title: 'Chapter-Wise Practice',
      desc: 'Master concepts at your own pace with MCQs, 1/2/3/5/10-mark questions, View Answer, explanations & retry.',
      icon: BookOpen,
      color: 'linear-gradient(135deg, #0d9488, #0284c7)',
      tab: 'practice',
    },
    {
      title: 'Configurable Mock Tests',
      desc: 'Choose full syllabus or selected chapters, custom mark distribution, server-side timer & auto-save.',
      icon: ClipboardCheck,
      color: 'linear-gradient(135deg, #ec4899, #8b5cf6)',
      tab: 'mock-test',
    },
    {
      title: 'Previous Public Papers',
      desc: 'Browse genuine board exam papers & official sample papers separated clearly by year and source.',
      icon: BookMarked,
      color: 'linear-gradient(135deg, #f97316, #fb7185)',
      tab: 'pyq-bank',
    },
    {
      title: 'Handwritten Answer Upload',
      desc: 'Type descriptive answers or upload multi-page JPG/PNG/PDF sheets with honest OCR & human-review flagging.',
      icon: Camera,
      color: 'linear-gradient(135deg, #6366f1, #06b6d4)',
      tab: 'mock-test',
    },
    {
      title: 'Semantic Evaluation & Badges',
      desc: 'Meaning-based concept scoring beyond literal wording, plus celebratory confetti & real achievement badges!',
      icon: Trophy,
      color: 'linear-gradient(135deg, #f59e0b, #fbbf24)',
      tab: 'progress',
    },
  ];

  return (
    <div style={{ minHeight: '100vh', background: '#f5f7ff', color: '#0f172a' }}>
      {/* Top Navbar */}
      <header className="landing-nav" style={{ background: 'rgba(255,255,255,0.92)', backdropFilter: 'blur(12px)', borderBottom: '1px solid #e0e7ff', position: 'sticky', top: 0, zIndex: 40 }}>
        <div className="landing-nav-inner" style={{ maxWidth: 1200, margin: '0 auto', padding: '14px 24px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <div className="brand-icon" style={{ width: 40, height: 40 }}>
              <GraduationCap size={22} />
            </div>
            <div>
              <div style={{ fontWeight: 800, fontSize: '1.18rem', color: '#0b1536', letterSpacing: '-0.02em' }}>Learnova AI</div>
              <div style={{ fontSize: '0.72rem', color: '#6d28d9', fontWeight: 600 }}>Learn Smarter. Shine Brighter.</div>
            </div>
          </div>

          <nav style={{ display: 'flex', gap: 20, fontSize: '0.9rem', fontWeight: 600, color: '#334155', flexWrap: 'wrap' }}>
            <a href="#features" style={{ textDecoration: 'none', color: 'inherit' }}>Features</a>
            <a href="#how-it-works" style={{ textDecoration: 'none', color: 'inherit' }}>How It Works</a>
            <a href="#curriculum" style={{ textDecoration: 'none', color: 'inherit' }}>TN Samacheer Kalvi</a>
          </nav>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            {authRole ? (
              <>
                <span style={{ fontSize: '0.82rem', fontWeight: 600, color: '#312e81' }}>
                  Signed in as <strong>{currentUser?.name || currentUser?.full_name || authRole}</strong>
                </span>
                <button
                  className="btn btn-primary btn-sm"
                  onClick={() => onEnterWorkspace?.(authRole === 'admin' ? 'admin' : 'dashboard')}
                >
                  {authRole === 'admin' ? 'Go to Admin Portal' : 'Go to Dashboard'} <ArrowRight size={14} />
                </button>
              </>
            ) : (
              <>
                <button className="btn btn-outline btn-sm" onClick={() => openModal('student-login')}>
                  Student Login
                </button>
                <button className="btn btn-primary btn-sm" onClick={() => openModal('student-register')}>
                  Register Free
                </button>
                <button className="btn btn-sm" style={{ background: '#0b1536', color: '#fff', border: 'none' }} onClick={() => openModal('admin-login')}>
                  <ShieldCheck size={14} /> Admin Portal
                </button>
              </>
            )}
          </div>
        </div>
      </header>

      <main style={{ maxWidth: 1200, margin: '0 auto', padding: '28px 24px 60px', display: 'flex', flexDirection: 'column', gap: 48 }}>
        {/* Editorial Split Hero */}
        <section className="ln-hero-editorial">
          <div style={{ position: 'relative', zIndex: 1 }}>
            <div className="ln-pill-warm">
              <Sparkles size={14} /> Tamil Nadu State Board (Samacheer Kalvi) • 10th, 11th &amp; 12th
            </div>
            <h1 style={{ fontSize: 'clamp(2.1rem, 4.1vw, 3.25rem)', fontWeight: 800, lineHeight: 1.1, letterSpacing: '-0.03em', color: '#1a1033' }}>
              Master Your <span style={{ color: '#0f766e' }}>Samacheer Kalvi</span> Exams with <span style={{ color: '#6d28d9' }}>Learnova AI</span>.
            </h1>
            <p style={{ marginTop: 16, fontSize: '1.05rem', color: '#475569', maxWidth: 590, lineHeight: 1.65 }}>
              Real Tamil Nadu SCERT textbooks, pure Unicode Tamil &amp; English question banks, 2024–2026 DGE public exam papers, transparent answer provenance, and meaning-based AI evaluation.
            </p>
            <div style={{ display: 'flex', gap: 12, marginTop: 26, flexWrap: 'wrap' }}>
              <button
                className="btn"
                style={{ background: 'linear-gradient(135deg, #0f766e, #0d9488)', color: '#fff', fontWeight: 800, border: 'none', padding: '13px 24px', borderRadius: 12, boxShadow: '0 8px 20px rgba(15,118,110,0.28)' }}
                onClick={() => openModal('student-register')}
              >
                Start Learning Free <ArrowRight size={16} />
              </button>
              <button
                className="btn btn-outline"
                style={{ padding: '13px 22px', borderRadius: 12, borderColor: '#cbd5e1', background: '#fff' }}
                onClick={() => openModal('student-login')}
              >
                Student Login
              </button>
              <button
                className="btn"
                style={{ background: '#ede9fe', color: '#5b21b6', border: '1px solid #ddd6fe', padding: '13px 20px', borderRadius: 12, fontWeight: 700 }}
                onClick={() => onEnterWorkspace?.('dashboard')}
              >
                Explore Workspace
              </button>
            </div>
          </div>
          <div className="ln-hero-panel">
            <div style={{ fontSize: '0.72rem', fontWeight: 800, letterSpacing: '0.09em', textTransform: 'uppercase', color: '#fde68a' }}>
              Exclusively Built For Tamil Nadu
            </div>
            <div style={{ fontSize: '1.25rem', fontWeight: 800, marginTop: 6, color: '#fff' }}>
              10th • 11th • 12th Standard
            </div>
            <div style={{ fontSize: '0.84rem', color: '#e2e8f0', marginTop: 4 }}>
              English &amp; தமிழ் Medium — Zero Cross-Board Mixing
            </div>
            <div className="ln-hero-stat-grid">
              <div className="ln-hero-stat">
                <strong>2024–26</strong>
                <span>DGE Public Papers</span>
              </div>
              <div className="ln-hero-stat">
                <strong>Part-I &amp; II</strong>
                <span>Tamil &amp; English Included</span>
              </div>
              <div className="ln-hero-stat">
                <strong>4-Tier</strong>
                <span>Answer Verification</span>
              </div>
              <div className="ln-hero-stat">
                <strong>Unicode</strong>
                <span>Crisp Tamil Fonts</span>
              </div>
            </div>
          </div>
        </section>

        {/* Feature Cards */}
        <section id="features">
          <div style={{ textAlign: 'center', marginBottom: 24 }}>
            <div style={{ fontSize: '0.8rem', fontWeight: 700, color: '#7c3aed', textTransform: 'uppercase', letterSpacing: '0.08em' }}>Everything In One Platform</div>
            <h2 style={{ fontSize: '1.9rem', fontWeight: 800, color: '#0b1536', marginTop: 4 }}>Built for Real Exam Success</h2>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(290px, 1fr))', gap: 18 }}>
            {featureCards.map((fc) => {
              const Icon = fc.icon;
              return (
                <div
                  key={fc.title}
                  className="card ln-hover-card"
                  style={{ cursor: 'pointer', display: 'flex', flexDirection: 'column', gap: 12, borderRadius: 18 }}
                  onClick={() => onEnterWorkspace?.(fc.tab)}
                >
                  <div style={{ width: 46, height: 46, borderRadius: 14, background: fc.color, color: '#fff', display: 'grid', placeItems: 'center' }}>
                    <Icon size={22} />
                  </div>
                  <h3 style={{ fontWeight: 800, fontSize: '1.08rem', color: '#0b1536' }}>{fc.title}</h3>
                  <p style={{ fontSize: '0.88rem', color: '#475569' }}>{fc.desc}</p>
                </div>
              );
            })}
          </div>
        </section>

        {/* How it works */}
        <section id="how-it-works" className="card" style={{ borderRadius: 22, padding: '32px', background: 'linear-gradient(135deg, #fff 0%, #ede9fe 100%)' }}>
          <h2 style={{ fontSize: '1.6rem', fontWeight: 800, color: '#0b1536', marginBottom: 18 }}>How Learnova AI Works</h2>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 16 }}>
            {[
              ['1. Pick Your Class & Medium', 'Tamil Nadu State Board — choose 10th, 11th, or 12th standard and English or Tamil medium.'],
              ['2. Read Real SCERT Textbooks', 'Browse downloaded official Samacheer Kalvi volumes with chapter jump and page references.'],
              ['3. Practise & Take Mocks', 'Use Chapter Practice, 2024–2026 DGE public papers, or configurable timed Online Mock Tests.'],
              ['4. Transparent Evaluation', 'Every answer clearly states Official, Teacher/Guide Reference, or AI-Generated Suggested source.'],
            ].map(([title, body]) => (
              <div key={title} style={{ background: '#fff', borderRadius: 16, padding: 18, border: '1px solid #ddd6fe' }}>
                <CheckCircle2 size={20} color="#0d9488" />
                <div style={{ fontWeight: 800, marginTop: 8, color: '#0b1536' }}>{title}</div>
                <p style={{ fontSize: '0.84rem', color: '#475569', marginTop: 4 }}>{body}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Dedicated TN State Board Curriculum Spotlight */}
        <section id="curriculum" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 18 }}>
          <div className="card ln-hover-card" style={{ borderTop: '4px solid #0d9488', borderRadius: 18, background: 'linear-gradient(180deg, #f0fdfa 0%, #ffffff 100%)' }}>
            <Award size={24} color="#0d9488" />
            <h3 style={{ marginTop: 10, fontWeight: 800, color: '#134e4a' }}>10th Standard (SSLC)</h3>
            <p style={{ fontSize: '0.88rem', color: '#475569', marginTop: 6 }}>
              Tamil (தமிழ்), English, Mathematics, Science &amp; Social Science — full book-back questions plus 2024–2026 DGE public exam papers in both mediums.
            </p>
          </div>
          <div className="card ln-hover-card" style={{ borderTop: '4px solid #d97706', borderRadius: 18, background: 'linear-gradient(180deg, #fffbeb 0%, #ffffff 100%)' }}>
            <BookOpen size={24} color="#d97706" />
            <h3 style={{ marginTop: 10, fontWeight: 800, color: '#78350f' }}>11th Standard (HSE Year 1)</h3>
            <p style={{ fontSize: '0.88rem', color: '#475569', marginTop: 6 }}>
              Tamil, English, Maths, Physics, Chemistry, Biology, Botany, Zoology, Computer Science, Commerce, Accountancy, Economics &amp; Humanities.
            </p>
          </div>
          <div className="card ln-hover-card" style={{ borderTop: '4px solid #7c3aed', borderRadius: 18, background: 'linear-gradient(180deg, #f5f3ff 0%, #ffffff 100%)' }}>
            <GraduationCap size={24} color="#7c3aed" />
            <h3 style={{ marginTop: 10, fontWeight: 800, color: '#4c1d95' }}>12th Standard (HSE Year 2)</h3>
            <p style={{ fontSize: '0.88rem', color: '#475569', marginTop: 6 }}>
              Focused board-exam readiness with SCERT textbooks, solved numericals, Tamil Unicode rendering, and 2024–2026 public exam booklets.
            </p>
          </div>
        </section>
      </main>

      <footer style={{ background: '#1a1033', color: '#e2e8f0', padding: '26px', textAlign: 'center', fontSize: '0.84rem' }}>
        <strong style={{ color: '#fff' }}>Learnova AI</strong> — Learn Smarter. Shine Brighter. • Exclusively for Tamil Nadu State Board (Samacheer Kalvi) 10th, 11th &amp; 12th Standards (English &amp; Tamil Mediums).
      </footer>

      {/* Auth Modal */}
      {authModal && (
        <div
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(11,21,54,0.62)',
            backdropFilter: 'blur(4px)',
            zIndex: 100,
            display: 'grid',
            placeItems: 'center',
            padding: 16,
          }}
        >
          <div className="card" style={{ width: '100%', maxWidth: 460, borderRadius: 20, position: 'relative' }}>
            <button
              aria-label="Close modal"
              onClick={() => setAuthModal(null)}
              style={{ position: 'absolute', top: 14, right: 14, border: 'none', background: '#f1f5f9', borderRadius: 8, width: 32, height: 32, display: 'grid', placeItems: 'center', cursor: 'pointer' }}
            >
              <X size={16} />
            </button>

            <h2 style={{ fontWeight: 800, fontSize: '1.3rem', color: '#0b1536', marginBottom: 4 }}>
              {authModal === 'student-register'
                ? 'Create Your Student Account'
                : authModal === 'admin-login'
                ? 'Admin Portal Login'
                : 'Student Login'}
            </h2>
            <p style={{ fontSize: '0.82rem', color: '#64748b', marginBottom: 14 }}>
              {authModal === 'admin-login'
                ? 'Role-protected administrator access for Learnova AI.'
                : 'English and Tamil mediums only (10th, 11th & 12th).'}
            </p>

            {error && <div className="alert alert-error" style={{ marginBottom: 12 }}>{error}</div>}

            {authModal === 'student-register' && (
              <form onSubmit={handleStudentRegister} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div className="form-group">
                  <label>Full Name</label>
                  <input value={name} onChange={(e) => setName(e.target.value)} required placeholder="Your name" />
                </div>
                <div className="form-group">
                  <label>Email</label>
                  <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required placeholder="you@example.com" />
                </div>
                <div className="form-group">
                  <label>Password (min 6 chars)</label>
                  <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={6} required />
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                  <div className="form-group">
                    <label>Board</label>
                    <select value="Tamil Nadu State Board" disabled>
                      <option value="Tamil Nadu State Board">Tamil Nadu State Board</option>
                    </select>
                  </div>
                  <div className="form-group">
                    <label>Standard</label>
                    <select value={standard} onChange={(e) => setStandard(e.target.value)}>
                      <option value="10th">10th</option>
                      <option value="11th">11th</option>
                      <option value="12th">12th</option>
                    </select>
                  </div>
                </div>
                <div className="form-group">
                  <label>Medium</label>
                  <select value={medium} onChange={(e) => setMedium(e.target.value)}>
                    <option value="English">English Medium</option>
                    <option value="Tamil">Tamil Medium</option>
                  </select>
                </div>
                {(standard === '11th' || standard === '12th') && (
                  <div className="form-group">
                    <label>Academic Group (Optional)</label>
                    <input value={academicGroup} onChange={(e) => setAcademicGroup(e.target.value)} placeholder="e.g., Bio-Maths, CS-Maths, Commerce" />
                  </div>
                )}
                <button type="submit" className="btn btn-primary" disabled={loading}>
                  {loading ? 'Creating Account...' : 'Create Learnova Account'}
                </button>
              </form>
            )}

            {authModal === 'student-login' && (
              <form onSubmit={handleStudentLogin} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div className="form-group">
                  <label>Email</label>
                  <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
                </div>
                <div className="form-group">
                  <label>Password</label>
                  <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
                </div>
                <button type="submit" className="btn btn-primary" disabled={loading}>
                  {loading ? 'Signing In...' : 'Login to Student Portal'}
                </button>
              </form>
            )}

            {authModal === 'admin-login' && (
              <form onSubmit={handleAdminLogin} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div className="form-group">
                  <label>Admin Username</label>
                  <input value={username} onChange={(e) => setUsername(e.target.value)} required />
                </div>
                <div className="form-group">
                  <label>Password</label>
                  <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
                </div>
                <button type="submit" className="btn" style={{ background: '#0b1536', color: '#fff', border: 'none' }} disabled={loading}>
                  {loading ? 'Signing In...' : 'Login to Admin Portal'}
                </button>
              </form>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
