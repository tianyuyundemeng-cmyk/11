from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import shutil, os, uuid, json
from datetime import datetime
from pathlib import Path

from backend.models import init_db, SessionLocal, Job
from backend.schemas import SubmitResponse, JobResult, FeedbackIn
from backend.tasks import enqueue_job, process_job_sync
from backend.utils.ocr import ocr_image
from backend.utils.vision import describe_image

BASE_DIR = Path(__file__).resolve().parent.parent
UPLOAD_DIR = os.getenv('UPLOAD_DIR', str(BASE_DIR / '..' / 'uploads'))
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = FastAPI(title="AI Education Local Server")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

init_db()

@app.post('/submit', response_model=SubmitResponse)
async def submit(domain: str = Form(...), text: str = Form(None), image: UploadFile = File(None)):
    # save upload
    job_id = str(uuid.uuid4())
    saved_paths = []
    if image:
        filename = f"{job_id}_{image.filename}"
        dest = os.path.join(UPLOAD_DIR, filename)
        with open(dest, 'wb') as f:
            shutil.copyfileobj(image.file, f)
        saved_paths.append(dest)

    # create DB job
    db = SessionLocal()
    job = Job(id=job_id, domain=domain, text=text or '', image_paths=json.dumps(saved_paths), status='queued', created_at=datetime.utcnow())
    db.add(job)
    db.commit()
    db.refresh(job)
    db.close()

    # enqueue processing (sync for MVP)
    try:
        process_job_sync(job_id)
    except Exception as e:
        # mark job as failed
        db = SessionLocal()
        job = db.query(Job).get(job_id)
        if job:
            job.status = 'failed'
            job.result = str(e)
            db.commit()
        db.close()
        raise HTTPException(status_code=500, detail=str(e))

    return SubmitResponse(job_id=job_id, status='completed')

@app.get('/result/{job_id}', response_model=JobResult)
def get_result(job_id: str):
    db = SessionLocal()
    job = db.query(Job).get(job_id)
    db.close()
    if not job:
        raise HTTPException(status_code=404, detail='job not found')
    return JobResult(job_id=job.id, status=job.status, answer=job.result or '', confidence=job.confidence or 0.0, need_human_review=job.need_human_review, sources=job.sources or '')

@app.post('/feedback')
def feedback(fb: FeedbackIn):
    db = SessionLocal()
    job = db.query(Job).get(fb.job_id)
    if not job:
        raise HTTPException(status_code=404, detail='job not found')
    # store simple feedback in job.extra_feedback
    job.feedback = json.dumps({'rating': fb.rating, 'comment': fb.comment})
    db.commit()
    db.close()
    return JSONResponse({'ok': True})