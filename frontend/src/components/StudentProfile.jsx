import { useEffect, useState } from 'react';
import { CheckCircle2, Save, UserCircle2 } from 'lucide-react';
import { api } from '../api';

export default function StudentProfile({ student, onProfileUpdated }) {
  const [name, setName] = useState(student?.name || '');
  const [board, setBoard] = useState(student?.board || 'Tamil Nadu State Board');
  const [standard, setStandard] = useState(student?.standard || '12th');
  const [medium, setMedium] = useState(student?.medium === 'Tamil' ? 'Tamil' : 'English');
  const [academicGroup, setAcademicGroup] = useState(student?.academic_group || '');
  const [academicYear, setAcademicYear] = useState(student?.academic_year || '2026-27');
  const [rollNumber, setRollNumber] = useState(student?.roll_number || '');
  const [preferredSubject, setPreferredSubject] = useState(student?.preferred_subject || '');
  const [groups, setGroups] = useState([]);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  useEffect(() => {
    if (!student) return;
    setName(student.name || '');
    setBoard(student.board || 'Tamil Nadu State Board');
    setStandard(student.standard || '12th');
    setMedium(student.medium === 'Tamil' ? 'Tamil' : 'English');
    setAcademicGroup(student.academic_group || '');
    setAcademicYear(student.academic_year || '2026-27');
    setRollNumber(student.roll_number || '');
    setPreferredSubject(student.preferred_subject || '');
  }, [student]);

  useEffect(() => {
    api
      .getAcademicGroups(board, standard)
      .then((res) => setGroups(res.groups || []))
      .catch(() => setGroups([]));
  }, [board, standard]);

  const handleSave = async (e) => {
    e.preventDefault();
    setSaving(true);
    setMsg('');
    setErr('');
    try {
      const res = await api.updateMyProfile({
        name,
        board,
        standard,
        medium,
        academic_group: academicGroup || null,
        academic_year: academicYear,
        roll_number: rollNumber || null,
        preferred_subject: preferredSubject || null,
      });
      onProfileUpdated?.(res.student);
      setMsg('Profile updated! Your sidebar, dashboard, and syllabus filters are now synced.');
    } catch (error) {
      setErr(error.message);
    } finally {
      setSaving(false);
    }
  };

  const [reminderStudy, setReminderStudy] = useState(60);
  const [reminderBreak, setReminderBreak] = useState(10);
  const [reminderEnabled, setReminderEnabled] = useState(true);
  const [reminderSound, setReminderSound] = useState(true);
  const [reminderSaved, setReminderSaved] = useState('');

  useEffect(() => {
    try {
      const raw = localStorage.getItem('learnova_study_reminder_prefs');
      if (raw) {
        const p = JSON.parse(raw);
        setReminderStudy(p.studyMinutes || 60);
        setReminderBreak(p.breakMinutes || 10);
        setReminderEnabled(p.enabled !== false);
        setReminderSound(p.soundEnabled !== false);
      }
    } catch { /* ignore */ }
  }, []);

  const saveReminderPrefs = (e) => {
    e.preventDefault();
    const sm = Math.min(180, Math.max(5, Number(reminderStudy) || 60));
    const bm = Math.min(60, Math.max(2, Number(reminderBreak) || 10));
    try {
      const prev = JSON.parse(localStorage.getItem('learnova_study_reminder_prefs') || '{}');
      localStorage.setItem(
        'learnova_study_reminder_prefs',
        JSON.stringify({ ...prev, studyMinutes: sm, breakMinutes: bm, enabled: reminderEnabled, soundEnabled: reminderSound })
      );
      window.dispatchEvent(new Event('learnova-reminder-prefs-changed'));
      setReminderSaved(`Saved! Break reminder set to ${sm} min study / ${bm} min break.`);
    } catch {
      setReminderSaved('Could not save reminder settings in this browser.');
    }
  };

  if (!student) {
    return (
      <div className="card" style={{ textAlign: 'center', padding: 48 }}>
        <UserCircle2 size={46} color="#7c3aed" />
        <h3 style={{ marginTop: 12 }}>Sign in to manage your student profile</h3>
        <p style={{ color: '#64748b', marginTop: 6 }}>
          Register or log in from the Learnova AI homepage to save your board, standard, medium, and academic group.
        </p>
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18, maxWidth: 780 }}>
      <div
        className="card"
        style={{
          background: 'linear-gradient(135deg, #fff1f2 0%, #fef3c7 100%)',
          border: '1.5px solid #fecdd3',
        }}
      >
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 18 }}>
        <div className="brand-icon" style={{ background: 'linear-gradient(135deg, #f43f5e, #fb923c)' }}>
          <UserCircle2 size={24} />
        </div>
        <div>
          <h2 style={{ fontSize: '1.25rem', fontWeight: 800, color: '#881337' }}>My Academic Profile</h2>
          <p style={{ fontSize: '0.84rem', color: '#9f1239' }}>
            Updating your profile automatically syncs your sidebar, dashboard, textbooks, and mock test filters.
          </p>
        </div>
      </div>

      {msg && (
        <div className="alert alert-success" style={{ marginBottom: 14, display: 'flex', alignItems: 'center', gap: 8 }}>
          <CheckCircle2 size={16} /> {msg}
        </div>
      )}
      {err && <div className="alert alert-error" style={{ marginBottom: 14 }}>{err}</div>}

      <form onSubmit={handleSave} style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
        <div className="form-group">
          <label>Full Name</label>
          <input value={name} onChange={(e) => setName(e.target.value)} required />
        </div>
        <div className="form-group">
          <label>Email (read-only)</label>
          <input value={student.email || ''} disabled />
        </div>
        <div className="form-group">
          <label>Board</label>
          <select value="Tamil Nadu State Board" disabled>
            <option value="Tamil Nadu State Board">Tamil Nadu State Board</option>
          </select>
        </div>
        <div className="form-group">
          <label>Standard</label>
          <select value={standard} onChange={(e) => setStandard(e.target.value)}>
            <option value="10th">10th Standard</option>
            <option value="11th">11th Standard</option>
            <option value="12th">12th Standard</option>
          </select>
        </div>
        <div className="form-group">
          <label>Medium (English & Tamil only)</label>
          <select value={medium} onChange={(e) => setMedium(e.target.value)}>
            <option value="English">English Medium</option>
            <option value="Tamil">Tamil Medium</option>
          </select>
        </div>
        <div className="form-group">
          <label>Academic Year</label>
          <input value={academicYear} onChange={(e) => setAcademicYear(e.target.value)} placeholder="2026-27" />
        </div>
        <div className="form-group" style={{ gridColumn: '1 / -1' }}>
          <label>Academic Group / Stream</label>
          <select value={academicGroup} onChange={(e) => setAcademicGroup(e.target.value)}>
            <option value="">Select group (recommended for 11th & 12th)</option>
            {groups.map((g) => (
              <option key={g.id} value={g.name}>{g.name}</option>
            ))}
          </select>
        </div>
        <div className="form-group">
          <label>Roll Number (Optional)</label>
          <input value={rollNumber} onChange={(e) => setRollNumber(e.target.value)} />
        </div>
        <div className="form-group">
          <label>Preferred Subject (Optional)</label>
          <input value={preferredSubject} onChange={(e) => setPreferredSubject(e.target.value)} placeholder="e.g., Physics" />
        </div>
        <div style={{ gridColumn: '1 / -1', marginTop: 6 }}>
          <button type="submit" className="btn btn-primary" disabled={saving}>
            <Save size={16} /> {saving ? 'Saving Profile...' : 'Save & Sync Profile'}
          </button>
        </div>
      </form>
      </div>

      {/* Study Break Reminder Preferences */}
      <form
        className="card"
        onSubmit={saveReminderPrefs}
        style={{ background: 'linear-gradient(135deg, #f5f3ff 0%, #ecfeff 100%)', border: '1.5px solid #ddd6fe' }}
      >
        <h3 style={{ fontSize: '1.08rem', fontWeight: 800, color: '#4c1d95', marginBottom: 6 }}>
          Active Study-Time & Break Reminder Preferences
        </h3>
        <p style={{ fontSize: '0.82rem', color: '#64748b', marginBottom: 12 }}>
          Timer counts only active study time and automatically pauses after 2 minutes of inactivity or when switching tabs.
        </p>
        {reminderSaved && <div className="alert alert-success" style={{ marginBottom: 10 }}>{reminderSaved}</div>}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 10 }}>
          <div className="form-group">
            <label>Active Study Interval (minutes)</label>
            <input type="number" min={5} max={180} value={reminderStudy} onChange={(e) => setReminderStudy(e.target.value)} />
          </div>
          <div className="form-group">
            <label>Break Duration (minutes)</label>
            <input type="number" min={2} max={60} value={reminderBreak} onChange={(e) => setReminderBreak(e.target.value)} />
          </div>
        </div>
        <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginBottom: 12, fontSize: '0.85rem' }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <input type="checkbox" checked={reminderEnabled} onChange={(e) => setReminderEnabled(e.target.checked)} />
            Enable break reminders
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <input type="checkbox" checked={reminderSound} onChange={(e) => setReminderSound(e.target.checked)} />
            Play gentle bell chime
          </label>
        </div>
        <button type="submit" className="btn btn-primary btn-sm">
          <Save size={14} /> Save Reminder Preferences
        </button>
      </form>
    </div>
  );
}
