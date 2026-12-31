import { useRef, useState } from 'react';
import { Camera, Crop, RotateCw, Trash2, UploadCloud } from 'lucide-react';
import { api } from '../api';

export default function HandwrittenUpload({
  uploadedImages = [],
  onImagesChange,
  disabled = false,
}) {
  const fileInputRef = useRef(null);
  const cameraInputRef = useRef(null);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState('');

  // Local staged previews before/after upload
  // Each item: { id, filename, previewUrl, rotation, cropped }
  const processAndUploadFiles = async (fileList) => {
    const files = Array.from(fileList || []);
    if (!files.length) return;

    const valid = [];
    for (const f of files) {
      const ext = f.name.toLowerCase();
      if (!ext.endsWith('.jpg') && !ext.endsWith('.jpeg') && !ext.endsWith('.png')) {
        setError(`"${f.name}" is not a valid JPG, JPEG, or PNG image.`);
        return;
      }
      if (f.size > 10 * 1024 * 1024) {
        setError(`"${f.name}" exceeds the 10 MB limit.`);
        return;
      }
      valid.push(f);
    }

    setError('');
    setUploading(true);
    try {
      const res = await api.uploadHandwrittenImages(valid);
      const added = res.images.map((img, idx) => ({
        id: img.id,
        filename: img.filename,
        previewUrl: URL.createObjectURL(valid[idx]),
        file: valid[idx],
        rotation: 0,
        ocr_status: img.ocr_status || 'unavailable',
        ocr_confidence: img.ocr_confidence,
        extracted_text: img.extracted_text || '',
        needs_human_review: Boolean(img.needs_human_review),
      }));
      onImagesChange([...uploadedImages, ...added]);
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  };

  const rotateAndReupload = async (idx) => {
    const item = uploadedImages[idx];
    if (!item || disabled) return;
    const newRot = (item.rotation + 90) % 360;

    const img = new Image();
    img.src = item.previewUrl;
    await new Promise((resolve) => {
      img.onload = resolve;
    });

    const canvas = document.createElement('canvas');
    const swap = newRot === 90 || newRot === 270;
    canvas.width = swap ? img.height : img.width;
    canvas.height = swap ? img.width : img.height;
    const ctx = canvas.getContext('2d');
    ctx.translate(canvas.width / 2, canvas.height / 2);
    ctx.rotate((newRot * Math.PI) / 180);
    ctx.drawImage(img, -img.width / 2, -img.height / 2);

    canvas.toBlob(async (blob) => {
      if (!blob) return;
      const rotatedFile = new File([blob], item.filename, { type: 'image/jpeg' });
      setUploading(true);
      try {
        const res = await api.uploadHandwrittenImages([rotatedFile]);
        const updated = [...uploadedImages];
        updated[idx] = {
          id: res.images[0].id,
          filename: res.images[0].filename,
          previewUrl: URL.createObjectURL(rotatedFile),
          file: rotatedFile,
          rotation: 0,
        };
        onImagesChange(updated);
      } catch (err) {
        setError(err.message);
      } finally {
        setUploading(false);
      }
    }, 'image/jpeg', 0.92);
  };

  const centerCropAndReupload = async (idx) => {
    const item = uploadedImages[idx];
    if (!item || disabled) return;
    const img = new Image();
    img.src = item.previewUrl;
    await new Promise((resolve) => {
      img.onload = resolve;
    });

    // Trim 10% margin around edges to focus on handwritten notebook area
    const marginX = Math.round(img.width * 0.1);
    const marginY = Math.round(img.height * 0.1);
    const w = Math.max(100, img.width - marginX * 2);
    const h = Math.max(100, img.height - marginY * 2);

    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(img, marginX, marginY, w, h, 0, 0, w, h);

    canvas.toBlob(async (blob) => {
      if (!blob) return;
      const croppedFile = new File([blob], item.filename, { type: 'image/jpeg' });
      setUploading(true);
      try {
        const res = await api.uploadHandwrittenImages([croppedFile]);
        const updated = [...uploadedImages];
        updated[idx] = {
          id: res.images[0].id,
          filename: res.images[0].filename,
          previewUrl: URL.createObjectURL(croppedFile),
          file: croppedFile,
          rotation: 0,
        };
        onImagesChange(updated);
      } catch (err) {
        setError(err.message);
      } finally {
        setUploading(false);
      }
    }, 'image/jpeg', 0.92);
  };

  const updateExtractedText = (idx, newText) => {
    const updated = [...uploadedImages];
    updated[idx] = { ...updated[idx], extracted_text: newText, confirmed: true };
    onImagesChange(updated);
  };

  const replaceImage = async (idx, file) => {
    if (!file || disabled) return;
    const ext = file.name.toLowerCase();
    if (!ext.endsWith('.jpg') && !ext.endsWith('.jpeg') && !ext.endsWith('.png') && !ext.endsWith('.webp') && !ext.endsWith('.pdf')) {
      setError(`"${file.name}" is not a supported image or PDF file.`);
      return;
    }
    setUploading(true);
    setError('');
    try {
      const res = await api.uploadHandwrittenImages([file]);
      const img = res.images[0];
      const updated = [...uploadedImages];
      updated[idx] = {
        id: img.id,
        filename: img.filename,
        previewUrl: URL.createObjectURL(file),
        file,
        rotation: 0,
        ocr_status: img.ocr_status || 'unavailable',
        ocr_confidence: img.ocr_confidence,
        extracted_text: img.extracted_text || '',
        needs_human_review: Boolean(img.needs_human_review),
      };
      onImagesChange(updated);
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  };

  const removeImage = (idx) => {
    if (disabled) return;
    const updated = uploadedImages.filter((_, i) => i !== idx);
    onImagesChange(updated);
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {error && <div className="alert alert-error">{error}</div>}

      <div
        className={`upload-dropzone ${dragging ? 'dragging' : ''}`}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (!disabled) processAndUploadFiles(e.dataTransfer.files);
        }}
      >
        <UploadCloud size={26} color="#2563eb" />
        <div style={{ fontWeight: 600, color: '#0b2545', fontSize: '0.92rem' }}>
          Drag & drop handwritten notebook photo(s) here
        </div>
        <div style={{ fontSize: '0.8rem', color: '#475569' }}>
          Supports JPG, JPEG, PNG (multi-page allowed for long answers)
        </div>

        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', justifyContent: 'center', marginTop: 6 }}>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={disabled || uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            <UploadCloud size={14} /> {uploading ? 'Uploading...' : 'Upload Photo'}
          </button>

          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={disabled || uploading}
            onClick={() => cameraInputRef.current?.click()}
          >
            <Camera size={14} /> Use Camera
          </button>
        </div>

        <input
          ref={fileInputRef}
          type="file"
          accept=".jpg,.jpeg,.png,.webp,.pdf,image/jpeg,image/png,image/webp,application/pdf"
          multiple
          hidden
          onChange={(e) => processAndUploadFiles(e.target.files)}
        />
        <input
          ref={cameraInputRef}
          type="file"
          accept="image/*"
          capture="environment"
          hidden
          onChange={(e) => processAndUploadFiles(e.target.files)}
        />
      </div>

      {uploadedImages.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))', gap: 12 }}>
          {uploadedImages.map((img, idx) => (
            <div
              key={`${img.id}-${idx}`}
              style={{
                border: '1px solid #dbe6f6',
                borderRadius: 10,
                padding: 8,
                background: '#f8fafc',
              }}
            >
              <img
                src={img.previewUrl}
                alt={`Page ${idx + 1}`}
                style={{
                  width: '100%',
                  height: 140,
                  objectFit: 'contain',
                  borderRadius: 6,
                  background: '#ffffff',
                }}
              />
              <div style={{ fontSize: '0.76rem', color: '#475569', margin: '6px 0', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                Page {idx + 1}: {img.filename}
              </div>
              <div style={{ fontSize: '0.71rem', marginBottom: 6 }}>
                <span
                  className={`badge ${
                    img.ocr_status === 'completed'
                      ? 'badge-green'
                      : img.ocr_status === 'low_confidence'
                      ? 'badge-amber'
                      : 'badge-red'
                  }`}
                >
                  {img.ocr_status === 'completed'
                    ? `OCR Ready${img.ocr_confidence ? ` (${Math.round(img.ocr_confidence * 100)}%)` : ''}`
                    : img.ocr_status === 'low_confidence'
                    ? 'Unclear — please verify'
                    : 'OCR unavailable — type below'}
                </span>
              </div>
              {!disabled && (
                <textarea
                  className="form-textarea"
                  rows={2}
                  placeholder="Review / type the text from this photo..."
                  value={img.extracted_text || ''}
                  onChange={(e) => updateExtractedText(idx, e.target.value)}
                  style={{ fontSize: '0.76rem', padding: '5px 7px', marginBottom: 6 }}
                />
              )}
              {!disabled && (
                <div style={{ display: 'flex', gap: 6, justifyContent: 'space-between', flexWrap: 'wrap' }}>
                  <label className="btn btn-outline btn-sm" title="Replace photo" style={{ cursor: 'pointer' }}>
                    Replace
                    <input
                      type="file"
                      accept=".jpg,.jpeg,.png,.webp,.pdf"
                      hidden
                      onChange={(e) => replaceImage(idx, e.target.files?.[0])}
                    />
                  </label>
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    title="Rotate 90°"
                    onClick={() => rotateAndReupload(idx)}
                  >
                    <RotateCw size={13} />
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    title="Trim margins (Crop)"
                    onClick={() => centerCropAndReupload(idx)}
                  >
                    <Crop size={13} />
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    title="Remove photo"
                    onClick={() => removeImage(idx)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
