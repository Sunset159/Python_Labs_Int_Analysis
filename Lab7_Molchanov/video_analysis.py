import os
import json
import subprocess
import argparse
import cv2
import pandas as pd
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.cluster import KMeans

# тяжелые библиотеки (whisper, yolo) импортируем внутри функций
# чтобы не жрать оперативку при простом запуске справки

# ==========================================
# Блок 1. Сбор и обработка видео
# ==========================================
def download_video(url, output_dir="data"):
    import yt_dlp
    os.makedirs(output_dir, exist_ok=True)
    ydl_opts = {
        # качаем лучшее видео mp4 + аудио m4a
        'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
        'outtmpl': f'{output_dir}/%(id)s.%(ext)s',
    }
    print(f"Скачивание видео: {url}")
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        video_path = ydl.prepare_filename(info)
        # сохраняем метаданные отдельно в json
        with open(f"{output_dir}/{info['id']}_meta.json", "w", encoding="utf-8") as f:
            json.dump({
                "id": info['id'], "title": info.get('title', ''), 
                "description": info.get('description', ''), "url": url
            }, f, ensure_ascii=False, indent=4)
    return video_path

def extract_audio(video_path, output_dir="data"):
    audio_path = os.path.join(output_dir, "audio.wav")
    print("Извлечение аудио...")
    # вызываем ffmpeg через консоль
    # -vn убирает видео, -ac 1 делает моно, -ar 16000 ставит частоту 16кгц (стандарт для whisper)
    subprocess.run([
        "ffmpeg", "-y", "-i", video_path, "-vn", 
        "-ac", "1", "-ar", "16000", audio_path
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return audio_path

def extract_frames(video_path, output_dir="data", fps=1):
    print("Извлечение кадров (1 кадр в секунду)...")
    os.makedirs(f"{output_dir}/frames", exist_ok=True)
    cap = cv2.VideoCapture(video_path)
    video_fps = cap.get(cv2.CAP_PROP_FPS)
    frames_data = []
    count = 0
    success = True
    while success:
        # прыгаем на нужную секунду через миллисекунды
        cap.set(cv2.CAP_PROP_POS_MSEC, (count * 1000))
        success, image = cap.read()
        if success:
            frame_path = f"{output_dir}/frames/frame_{count:04d}.jpg"
            cv2.imwrite(frame_path, image)
            frames_data.append({"time_sec": count, "path": frame_path})
            count += 1
    cap.release()
    return frames_data

# ==========================================
# Блок 2. Распознавание речи и объектов
# ==========================================
def transcribe_audio(audio_path, output_dir="data"):
    import whisper
    print("Запуск Whisper (распознавание речи)... Это может занять время")
    # base быстрый, small точнее но дольше
    model = whisper.load_model("base")
    result = model.transcribe(audio_path, language="ru")
    
    segments = result["segments"]
    with open(f"{output_dir}/transcript.json", "w", encoding="utf-8") as f:
        json.dump(segments, f, ensure_ascii=False, indent=4)
    return segments

def detect_objects(frames_data, output_dir="data"):
    from ultralytics import YOLO
    print("Запуск YOLOv8 (детекция объектов)...")
    # yolov8n.pt это самая легкая и быстрая модель
    model = YOLO("yolov8n.pt")
    
    detections = []
    for frame_info in frames_data:
        results = model(frame_info["path"], verbose=False)
        # вытаскиваем только имена классов без координат
        objects = []
        for r in results:
            for c in r.boxes.cls:
                objects.append(model.names[int(c)])
        
        detections.append({
            "time_sec": frame_info["time_sec"],
            "objects": list(set(objects)) # оставляем уникальные объекты
        })
        
    with open(f"{output_dir}/detections.json", "w", encoding="utf-8") as f:
        json.dump(detections, f, ensure_ascii=False, indent=4)
    return detections

# ==========================================
# Блок 3. Тематическая группировка (Кластеризация)
# ==========================================
def cluster_videos(videos_metadata, n_clusters=3, output_dir="data"):
    print(f"Кластеризация видео на {n_clusters} тем...")
    
    # склеиваем заголовок и описание для tf-idf
    docs = [f"{v.get('title', '')} {v.get('description', '')}" for v in videos_metadata]
    
    vectorizer = TfidfVectorizer(max_features=5000, stop_words=None)
    X = vectorizer.fit_transform(docs)
    
    kmeans = KMeans(n_clusters=n_clusters, random_state=42, n_init=10)
    labels = kmeans.fit_predict(X)
    
    results = []
    for v, label in zip(videos_metadata, labels):
        v_copy = v.copy()
        v_copy["cluster"] = int(label)
        results.append(v_copy)
        
    with open(f"{output_dir}/clusters.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=4)
    return results

# ==========================================
# Блок 4. Интерфейс поиска (FastAPI)
# ==========================================
def run_api():
    from fastapi import FastAPI
    import uvicorn
    import json
    
    app = FastAPI(title="Video Semantic Search")
    
    # подгружаем субтитры для поиска
    try:
        with open("data/transcript.json", "r", encoding="utf-8") as f:
            index = json.load(f)
    except FileNotFoundError:
        index = []
        print("Внимание: transcript.json не найден. API вернет пустые результаты")
    
    @app.get("/search")
    def search(q: str):
        hits = []
        for seg in index:
            if q.lower() in seg["text"].lower():
                # в реале тут должен быть реальный id и ссылка
                hits.append({
                    "video": "data/test_video.mp4", 
                    "start": seg["start"],
                    "text": seg["text"],
                    "url_with_time": f"https://youtu.be/VIDEO_ID?t={int(seg['start'])}"
                })
        return {"query": q, "results": hits}
    
    print("API запущено на http://127.0.0.1:8000/docs")
    uvicorn.run(app, host="127.0.0.1", port=8000)

# ==========================================
# CLI Главный обработчик
# ==========================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Multimodal Video Analysis Pipeline")
    parser.add_argument("--step", type=str, required=True, 
                        choices=["download", "extract", "transcribe", "detect", "cluster", "api"],
                        help="Шаг пайплайна для запуска")
    parser.add_argument("--url", type=str, help="URL видео (для шага download)")
    parser.add_argument("--video_path", type=str, help="Путь к локальному видео")
    parser.add_argument("--clusters", type=int, default=3, help="Количество кластеров")
    
    args = parser.parse_args()
    
    if args.step == "download" and args.url:
        download_video(args.url)
        
    elif args.step == "extract" and args.video_path:
        extract_audio(args.video_path)
        extract_frames(args.video_path)
        
    elif args.step == "transcribe":
        # требует чтобы шаг extract уже отработал и создал data/audio.wav
        transcribe_audio("data/audio.wav")
        
    elif args.step == "detect":
        # читаем все нарезанные кадры и скармливаем yolo
        frames = [{"time_sec": int(f.split('_')[1].split('.')[0]), "path": f"data/frames/{f}"} 
                  for f in sorted(os.listdir("data/frames")) if f.endswith(".jpg")]
        detect_objects(frames)
        
    elif args.step == "cluster":
        # читаем метаданные всех скачанных видео
        meta_files = [f for f in os.listdir("data") if f.endswith("_meta.json")]
        videos_metadata = []
        for mf in meta_files:
            with open(f"data/{mf}", "r", encoding="utf-8") as f:
                videos_metadata.append(json.load(f))
        
        # если данных нет кидаем фейк чтобы проверить кластеризацию
        if not videos_metadata:
            videos_metadata = [
                {"title": "Обзор нового iPhone", "description": "Смартфон Apple камера"},
                {"title": "Игра Бавария Реал", "description": "Футбол голы матч"},
                {"title": "Новости экономики", "description": "Банк инфляция ставка"}
            ] * 5 
            
        cluster_videos(videos_metadata, n_clusters=args.clusters)
        
    elif args.step == "api":
        run_api()