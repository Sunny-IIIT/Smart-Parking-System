import cv2
import numpy as np
import os

def create_parking_video(output_path='unified_smart_parking/data/sample_parking.mp4', width=1280, height=720, fps=30):
    src_dir = 'Smart-Parking-Management-System-YOLOV8'
    image_names = [
        ('no_lot.jpeg', 120),       # 4.0s: Empty lot (0 cars)
        ('Partial5.jpeg', 120),     # 4.0s: First cars arrive (2 cars)
        ('Partial_2.jpeg', 150),    # 5.0s: More cars arrive (slots filled)
        ('Partial.jpeg', 150),      # 5.0s: Busy lot (5 cars)
        ('partial3.jpeg', 120),     # 4.0s: Departure phase
    ]
    
    # Load and resize images to 1280x720
    loaded_images = []
    for name, duration in image_names:
        p = os.path.join(src_dir, name)
        img = cv2.imread(p)
        if img is None:
            raise FileNotFoundError(f"Image {p} not found")
        resized = cv2.resize(img, (width, height), interpolation=cv2.INTER_AREA)
        loaded_images.append((resized, duration))
        
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    temp_output = output_path + '.tmp.mp4'
    writer = cv2.VideoWriter(temp_output, fourcc, fps, (width, height))
    
    fade_frames = 24  # 0.8s smooth cross-fade transition
    
    num_stages = len(loaded_images)
    for i in range(num_stages):
        current_img, hold_duration = loaded_images[i]
        next_img, _ = loaded_images[(i + 1) % num_stages]
        
        # Hold current state
        for _ in range(hold_duration):
            writer.write(current_img)
            
        # Crossfade to next state
        for f in range(fade_frames):
            alpha = (f + 1) / float(fade_frames)
            blended = cv2.addWeighted(next_img, alpha, current_img, 1.0 - alpha, 0)
            writer.write(blended)
            
    writer.release()
    
    # Safely replace existing sample_parking.mp4
    if os.path.exists(output_path):
        os.remove(output_path)
    os.rename(temp_output, output_path)
    print(f"[VideoGen] Successfully created smooth 1280x720 parking video: {output_path}")

if __name__ == '__main__':
    create_parking_video()
