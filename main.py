import os
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials

# อนุญาตให้ทดสอบ OAuth ผ่าน HTTP (localhost) ได้
os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'

# *** เพิ่มบรรทัดนี้ลงไปเพื่อบอกให้ระบบยอมรับ Scope ที่หน้าตาเปลี่ยนไป ***
os.environ['OAUTHLIB_RELAX_TOKEN_SCOPE'] = '1'

app = FastAPI()

# เพิ่ม Middleware สำหรับเก็บ Session (เช่น ข้อมูล Token)
# secret_key ควรเปลี่ยนเป็นค่าที่คาดเดายากเมื่อใช้งานจริง
app.add_middleware(
    SessionMiddleware, 
    secret_key=os.urandom(24),
    same_site="lax",      # อนุญาตให้ส่ง Cookie กลับมาได้หลังจากการ Redirect
    https_only=False      # ยอมให้ใช้ผ่าน HTTP ธรรมดาได้ตอนรันทดสอบ
)

CLIENT_SECRETS_FILE = "credentials.json"
SCOPES = [
    'https://www.googleapis.com/auth/classroom.courses.readonly',
    'https://www.googleapis.com/auth/classroom.coursework.me.readonly'
]

@app.get("/")
async def serve_frontend(request: Request):
    # เช็คว่าล็อกอินหรือยัง ถ้ายังให้โยนไปหน้า /login
    credentials_dict = request.session.get('credentials')
    if not credentials_dict:
        return RedirectResponse(url="/login")
    
    # ถ้าล็อกอินแล้ว ให้โหลดไฟล์ index.html ขึ้นมาแสดง
    try:
        with open("index.html", "r", encoding="utf-8") as f:
            html_content = f.read()
        return HTMLResponse(content=html_content)
    except FileNotFoundError:
        return HTMLResponse(content="<h2>ไม่พบไฟล์ index.html กรุณาสร้างไฟล์นี้ในโฟลเดอร์โปรเจกต์</h2>", status_code=404)

@app.get("/api/tasks")
async def get_tasks(request: Request):
    credentials_dict = request.session.get('credentials')
    
    if not credentials_dict:
        return RedirectResponse(url="/login")

    creds = Credentials(**credentials_dict)
    service = build('classroom', 'v1', credentials=creds)
    
    try:
        # 1. ดึงข้อมูลวิชาเรียนทั้งหมด
        results = service.courses().list(pageSize=100).execute()
        courses = results.get('courses', [])
        
        if not courses:
            return {"message": "ไม่พบรายวิชา"}

        all_courses_data = []
        
        # 2. วนลูปเข้าไปในแต่ละรายวิชา
        for course in courses:
            course_id = course['id']
            course_name = course['name']
            course_state = course.get('courseState', '')

            if course_state in ['ARCHIVED', 'DECLINED']:
                continue
                
            try:
                # ดึงข้อมูลงาน (CourseWork) ทั้งหมด
                coursework_result = service.courses().courseWork().list(courseId=course_id).execute()
                courseworks = coursework_result.get('courseWork', [])
                
                # *** ส่วนที่เพิ่มเข้ามา: ดึงสถานะการส่งงานทั้งหมดของวิชานี้ ***
                # ใช้ courseWorkId='-' เพื่อบอก API ว่า "เอาของทุกงานมาเลย" จะได้ยิง API แค่รอบเดียว
                submissions_result = service.courses().courseWork().studentSubmissions().list(
                    courseId=course_id,
                    courseWorkId='-',
                    userId='me'
                ).execute()
                submissions = submissions_result.get('studentSubmissions', [])
                
                # สร้าง Dictionary เอาไว้จับคู่ ID งาน -> สถานะการส่ง
                sub_status_map = {}
                for sub in submissions:
                    sub_status_map[sub.get('courseWorkId')] = sub.get('state')
                
                tasks = []
                for work in courseworks:
                    work_id = work.get('id')
                    title = work.get('title')
                    due_date = work.get('dueDate')
                    
                    if due_date:
                        date_str = f"{due_date.get('day'):02d}/{due_date.get('month'):02d}/{due_date.get('year')}"
                    else:
                        date_str = "ไม่มีกำหนดส่ง"
                    
                    # *** ตรวจสอบสถานะการส่งงานและแปลงเป็นภาษาไทย ***
                    raw_status = sub_status_map.get(work_id, "UNKNOWN")
                    
                    if raw_status == "TURNED_IN":
                        status_th = "ส่งแล้ว"
                    elif raw_status == "RETURNED":
                        status_th = "ตรวจแล้ว (คืนคะแนน)"
                    elif raw_status in ["CREATED", "NEW", "RECLAIMED_BY_STUDENT"]:
                        status_th = "ยังไม่ส่ง"
                    else:
                        status_th = "ไม่ทราบสถานะ"
                        
                    tasks.append({
                        "id": work_id,
                        "title": title, 
                        "due_date": date_str,
                        "status": status_th,        # <--- ข้อความสถานะภาษาไทย
                        "raw_status": raw_status,   # <--- เก็บค่าดั้งเดิมไว้ด้วย เผื่อเอาไปทำเงื่อนไขสี (if/else) บน Frontend
                        "link": work.get('alternateLink')
                    })
                    
                all_courses_data.append({
                    "course_id": course_id,
                    "course": course_name,
                    "total_tasks": len(tasks),
                    "tasks": tasks
                })
                
            except Exception as e:
                all_courses_data.append({
                    "course": course_name,
                    "error": f"ไม่สามารถดึงข้อมูลได้: {str(e)}"
                })
                
        return {"data": all_courses_data}
        
    except Exception as e:
        return {"error": str(e)}

@app.get("/login")
async def login(request: Request):
    flow = Flow.from_client_secrets_file(CLIENT_SECRETS_FILE, scopes=SCOPES)
    flow.redirect_uri = str(request.url_for('oauth2callback'))
    
    # เพิ่ม access_type='offline' เพื่อขอ Refresh Token ด้วย
    authorization_url, state = flow.authorization_url(
        prompt='consent',
        access_type='offline' 
    )
    
    request.session['state'] = state
    
    # *** เพิ่มโค้ดส่วนนี้: เก็บ code_verifier ลงใน Session ***
    if hasattr(flow, 'code_verifier'):
        request.session['code_verifier'] = flow.code_verifier
        
    return RedirectResponse(url=authorization_url)

@app.get("/oauth2callback")
async def oauth2callback(request: Request):
    state = request.session.get('state')
    if not state:
        return {"error": "ไม่พบ State ใน Session"}

    flow = Flow.from_client_secrets_file(CLIENT_SECRETS_FILE, scopes=SCOPES, state=state)
    flow.redirect_uri = str(request.url_for('oauth2callback'))

    # *** เพิ่มโค้ดส่วนนี้: ดึง code_verifier กลับมาใช้งาน ***
    code_verifier = request.session.get('code_verifier')
    if code_verifier:
        flow.code_verifier = code_verifier

    # นำ URL ที่ Google Redirect กลับมา ดึงเอา Code ไปแลกเป็น Token
    authorization_response = str(request.url)
    flow.fetch_token(authorization_response=authorization_response)
    
    # เก็บ Token ลง Session ไว้ใช้ในหน้าอื่นต่อ
    credentials = flow.credentials
    request.session['credentials'] = {
        'token': credentials.token,
        'refresh_token': credentials.refresh_token,
        'token_uri': credentials.token_uri,
        'client_id': credentials.client_id,
        'client_secret': credentials.client_secret,
        'scopes': credentials.scopes
    }
    
    return RedirectResponse(url="/")