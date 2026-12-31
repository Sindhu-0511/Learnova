import {
  Activity,
  Award,
  BarChart3,
  BookMarked,
  BookOpen,
  ClipboardCheck,
  Database,
  FileArchive,
  FileCheck2,
  Globe,
  GraduationCap,
  History,
  Home,
  KeyRound,
  LayoutDashboard,
  Library,
  LogOut,
  ShieldCheck,
  TrendingUp,
  UserCircle2,
  Users,
  X,
} from 'lucide-react';

const STUDENT_NAV = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'library', label: 'My Textbooks', icon: Library },
  { id: 'practice', label: 'Chapter Practice', icon: BookOpen },
  { id: 'mock-test', label: 'Online Mock Test', icon: ClipboardCheck },
  { id: 'pyq-bank', label: 'Previous Public Papers', icon: BookMarked },
  { id: 'results', label: 'My Results', icon: BarChart3 },
  { id: 'progress', label: 'My Progress', icon: TrendingUp },
  { id: 'profile', label: 'My Profile', icon: UserCircle2 },
];

const ADMIN_NAV = [
  { id: 'admin', section: 'overview', label: 'Admin Dashboard', icon: ShieldCheck },
  { id: 'admin', section: 'students', label: 'Student Management', icon: Users },
  { id: 'admin', section: 'external', label: 'External Resources', icon: Globe },
  { id: 'admin', section: 'syllabus', label: 'Syllabus Management', icon: BookOpen },
  { id: 'admin', section: 'textbooks', label: 'Textbook Management', icon: Library },
  { id: 'admin', section: 'pdfs', label: 'PDF Dataset', icon: Database },
  { id: 'admin', section: 'pyqs', label: 'Previous-Year Papers', icon: FileArchive },
  { id: 'admin', section: 'questions', label: 'Question Bank', icon: ClipboardCheck },
  { id: 'admin', section: 'answers', label: 'Answer Keys & Schemes', icon: KeyRound },
  { id: 'admin', section: 'tests', label: 'Test Management', icon: Award },
  { id: 'admin', section: 'reviews', label: 'Evaluation Review', icon: FileCheck2 },
  { id: 'admin', section: 'history', label: 'Import History', icon: History },
  { id: 'admin', section: 'health', label: 'System Health', icon: Activity },
];

export default function Sidebar({
  activeTab,
  setActiveTab,
  adminSection,
  setAdminSection,
  student,
  adminUser,
  authRole,
  selectedBoard,
  selectedStandard,
  selectedMedium,
  isOpen,
  onClose,
  onBackHome,
  onLogout,
}) {
  const isAdmin = authRole === 'admin';
  const items = isAdmin ? ADMIN_NAV : STUDENT_NAV;
  const profileDiffers =
    !isAdmin &&
    student &&
    (student.board !== selectedBoard ||
      student.standard !== selectedStandard ||
      student.medium !== selectedMedium);

  return (
    <aside className={`sidebar ${isOpen ? 'open' : ''}`}>
      <div className="sidebar-brand" style={{ justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <div className="brand-icon">
            <GraduationCap size={24} />
          </div>
          <div>
            <div className="brand-title">Learnova AI</div>
            <div className="brand-sub">Learn Smarter. Shine Brighter.</div>
          </div>
        </div>
        <button
          className="menu-toggle"
          onClick={onClose}
          aria-label="Close navigation"
          style={{ background: 'rgba(255,255,255,0.12)', color: '#fff', border: 'none' }}
        >
          <X size={18} />
        </button>
      </div>

      <div style={{ fontSize: '0.68rem', fontWeight: 700, letterSpacing: '0.08em', textTransform: 'uppercase', color: '#93c5fd', marginTop: 16, paddingLeft: 12 }}>
        {isAdmin ? 'Admin Portal' : 'Student Portal'}
      </div>

      <nav className="nav-list" style={{ marginTop: 8, overflowY: 'auto' }}>
        <button
          className="nav-item"
          onClick={() => {
            onBackHome?.();
            onClose();
          }}
        >
          <Home size={18} />
          <span>Home Page</span>
        </button>

        {items.map((item) => {
          const Icon = item.icon;
          const isActive = isAdmin
            ? activeTab === 'admin' && (adminSection || 'overview') === item.section
            : activeTab === item.id;
          return (
            <button
              key={isAdmin ? item.section : item.id}
              className={`nav-item ${isActive ? 'active' : ''}`}
              onClick={() => {
                setActiveTab(item.id);
                if (isAdmin && item.section && setAdminSection) {
                  setAdminSection(item.section);
                }
                onClose();
              }}
            >
              <Icon size={17} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>

      <div className="sidebar-footer">
        <div className="student-pill">
          <div className="student-pill-name">
            {isAdmin
              ? adminUser?.full_name || 'Platform Administrator'
              : student
              ? student.name
              : 'Guest Student'}
          </div>
          <div className="student-pill-meta">
            {isAdmin
              ? 'Admin Session'
              : student
              ? `Profile: ${student.board} • ${student.standard} (${student.medium})`
              : `Viewing: ${selectedBoard} • ${selectedStandard} (${selectedMedium})`}
          </div>
          {profileDiffers && (
            <div style={{ marginTop: 4, fontSize: '0.72rem', color: '#fde047' }}>
              Viewing: {selectedBoard} • {selectedStandard} ({selectedMedium})
            </div>
          )}
          {authRole && (
            <button
              type="button"
              onClick={onLogout}
              style={{
                marginTop: 8,
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                background: 'rgba(255,255,255,0.16)',
                border: 'none',
                color: '#fff',
                padding: '6px 11px',
                borderRadius: 8,
                fontSize: '0.76rem',
                cursor: 'pointer',
                fontWeight: 600,
              }}
            >
              <LogOut size={12} /> Logout
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}
