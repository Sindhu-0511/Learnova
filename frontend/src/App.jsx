import { Suspense, lazy, useEffect, useState } from 'react';
import { Home, LogOut, Menu } from 'lucide-react';
import { api, getAuthToken, setAuthSession } from './api';
import Sidebar from './components/Sidebar';
import StudyBreakReminder from './components/StudyBreakReminder';

const LandingPage = lazy(() => import('./components/LandingPage'));
const StudentDashboard = lazy(() => import('./components/StudentDashboard'));
const DigitalLibrary = lazy(() => import('./components/DigitalLibrary'));
const PracticeGenerator = lazy(() => import('./components/PracticeGenerator'));
const MockTestRunner = lazy(() => import('./components/MockTestRunner'));
const ResultDashboard = lazy(() => import('./components/ResultDashboard'));
const StudentProgress = lazy(() => import('./components/StudentProgress'));
const StudentProfile = lazy(() => import('./components/StudentProfile'));
const AdminDashboard = lazy(() => import('./components/AdminDashboard'));

function PageLoader({ label = 'Loading view...' }) {
  return (
    <div style={{ padding: '48px 24px', textAlign: 'center', color: '#68665F', fontSize: '0.95rem' }}>
      {label}
    </div>
  );
}

const PAGE_TITLES = {
  dashboard: 'Student Dashboard',
  library: 'My Textbooks — Digital Library',
  practice: 'Chapter-Wise Practice',
  'mock-test': 'Online Mock Test',
  'pyq-bank': 'Previous Public Examination Papers',
  results: 'My Results',
  progress: 'My Progress & Achievements',
  profile: 'My Academic Profile',
  admin: 'Admin Portal',
};

export default function App() {
  const [showLanding, setShowLanding] = useState(() => !getAuthToken());
  const [authRole, setAuthRole] = useState(() => localStorage.getItem('smartlearn_role') || '');
  const [adminUser, setAdminUser] = useState(null);

  const [activeTab, setActiveTab] = useState('dashboard');
  const [adminSection, setAdminSection] = useState('overview');
  const [sidebarOpen, setSidebarOpen] = useState(false);

  const [selectedBoard, setSelectedBoard] = useState('Tamil Nadu State Board');
  const [selectedStandard, setSelectedStandard] = useState('12th');
  const [selectedMedium, setSelectedMedium] = useState('English');
  const [selectedSubject, setSelectedSubject] = useState('');
  const [student, setStudent] = useState(null);
  const [latestResult, setLatestResult] = useState(null);
  const [datasetVersion, setDatasetVersion] = useState(0);

  const syncStudentState = (stu) => {
    setStudent(stu);
    if (!stu) return;
    setSelectedBoard(stu.board || 'Tamil Nadu State Board');
    setSelectedStandard(stu.standard || '12th');
    setSelectedMedium(stu.medium === 'Tamil' ? 'Tamil' : 'English');
  };

  useEffect(() => {
    if (!getAuthToken()) return;
    api
      .getMe()
      .then((me) => {
        if (!me.authenticated) {
          setAuthSession('', '');
          setAuthRole('');
          return;
        }
        setAuthRole(me.role);
        if (me.role === 'student' && me.student) {
          syncStudentState(me.student);
        } else if (me.role === 'admin' && me.admin) {
          setAdminUser(me.admin);
          setActiveTab('admin');
        }
      })
      .catch(() => {});
  }, []);

  const handleAuthSuccess = ({ role, student: stu, admin }) => {
    setAuthRole(role);
    setShowLanding(false);
    if (role === 'student' && stu) {
      syncStudentState(stu);
      setActiveTab('dashboard');
    } else if (role === 'admin') {
      setAdminUser(admin);
      setActiveTab('admin');
      setAdminSection('overview');
    }
  };

  const handleLogout = () => {
    setAuthSession('', '');
    setAuthRole('');
    setStudent(null);
    setAdminUser(null);
    setShowLanding(true);
  };

  const handleTestSubmitted = (result) => {
    setLatestResult(result);
    setActiveTab('results');
  };

  const handleDatasetChanged = () => {
    setDatasetVersion((v) => v + 1);
  };

  if (showLanding) {
    return (
      <Suspense fallback={<PageLoader label="Loading Learnova AI..." />}>
        <LandingPage
          authRole={authRole}
          currentUser={authRole === 'admin' ? adminUser : student}
          onEnterWorkspace={(tab) => {
            setShowLanding(false);
            setActiveTab(tab || (authRole === 'admin' ? 'admin' : 'dashboard'));
          }}
          onAuthSuccess={handleAuthSuccess}
        />
      </Suspense>
    );
  }

  return (
    <div className="app-shell">
      <Sidebar
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        adminSection={adminSection}
        setAdminSection={setAdminSection}
        student={student}
        adminUser={adminUser}
        authRole={authRole}
        selectedBoard={selectedBoard}
        selectedStandard={selectedStandard}
        selectedMedium={selectedMedium}
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        onBackHome={() => setShowLanding(true)}
        onLogout={handleLogout}
      />

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              className="menu-toggle"
              onClick={() => setSidebarOpen(true)}
              aria-label="Open menu"
            >
              <Menu size={20} />
            </button>
            <div>
              <div style={{ fontWeight: 800, fontSize: '1.06rem', color: '#263B35' }}>
                {PAGE_TITLES[activeTab] || 'Learnova AI'}
              </div>
              <div style={{ fontSize: '0.78rem', color: '#68665F' }}>
                <strong>{selectedBoard}</strong> • <strong>{selectedStandard}</strong> •{' '}
                {selectedMedium} Medium
                {selectedSubject ? ` • ${selectedSubject}` : ''}
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {authRole !== 'admin' && <StudyBreakReminder />}
            <span className="badge badge-blue">{selectedBoard}</span>
            <span className="badge badge-blue">{selectedStandard} Std</span>
            <span className="badge" style={{ background: '#F2EBE0', color: '#7A5833', border: '1px solid #DECBB0' }}>{selectedMedium}</span>
            {selectedSubject && <span className="badge badge-green">{selectedSubject}</span>}
            <button className="btn btn-outline btn-sm" onClick={() => setShowLanding(true)}>
              <Home size={14} /> Home
            </button>
            {authRole && (
              <button className="btn btn-outline btn-sm" onClick={handleLogout}>
                <LogOut size={14} /> Logout
              </button>
            )}
          </div>
        </header>

        <main className="page-content">
          <Suspense fallback={<PageLoader />}>
            {activeTab === 'dashboard' && (
            <StudentDashboard
              selectedBoard={selectedBoard}
              setSelectedBoard={setSelectedBoard}
              selectedStandard={selectedStandard}
              setSelectedStandard={setSelectedStandard}
              selectedMedium={selectedMedium}
              setSelectedMedium={setSelectedMedium}
              selectedSubject={selectedSubject}
              setSelectedSubject={setSelectedSubject}
              student={student}
              setStudent={syncStudentState}
              datasetVersion={datasetVersion}
              onNavigate={setActiveTab}
            />
          )}

          {activeTab === 'library' && (
            <DigitalLibrary
              selectedBoard={selectedBoard}
              setSelectedBoard={setSelectedBoard}
              selectedStandard={selectedStandard}
              setSelectedStandard={setSelectedStandard}
              selectedMedium={selectedMedium}
              setSelectedMedium={setSelectedMedium}
            />
          )}

          {(activeTab === 'practice' || activeTab === 'pyq-bank') && (
            <PracticeGenerator
              key={activeTab}
              initialMode={activeTab === 'pyq-bank' ? 'pyq' : 'practice'}
              selectedBoard={selectedBoard}
              setSelectedBoard={setSelectedBoard}
              selectedStandard={selectedStandard}
              setSelectedStandard={setSelectedStandard}
              selectedMedium={selectedMedium}
              setSelectedMedium={setSelectedMedium}
              selectedSubject={selectedSubject}
              setSelectedSubject={setSelectedSubject}
              datasetVersion={datasetVersion}
            />
          )}

          {activeTab === 'mock-test' && (
            <MockTestRunner
              selectedBoard={selectedBoard}
              setSelectedBoard={setSelectedBoard}
              selectedStandard={selectedStandard}
              setSelectedStandard={setSelectedStandard}
              selectedMedium={selectedMedium}
              setSelectedMedium={setSelectedMedium}
              selectedSubject={selectedSubject}
              setSelectedSubject={setSelectedSubject}
              student={student}
              datasetVersion={datasetVersion}
              onTestSubmitted={handleTestSubmitted}
            />
          )}

          {activeTab === 'results' && (
            <ResultDashboard
              result={latestResult}
              student={student}
              onSelectResult={setLatestResult}
              onStartAnother={() => setActiveTab('mock-test')}
            />
          )}

          {activeTab === 'progress' && <StudentProgress student={student} />}

          {activeTab === 'profile' && (
            <StudentProfile student={student} onProfileUpdated={syncStudentState} />
          )}

          {activeTab === 'admin' && authRole === 'admin' && (
            <AdminDashboard
              onDatasetChanged={handleDatasetChanged}
              initialSection={adminSection}
            />
          )}
          </Suspense>
        </main>
      </div>
    </div>
  );
}
