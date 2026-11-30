import shutil
def collapse_subfolders(tex_file_path):
  # find subfolders
  all_files = [f for f in target_folder.iterdir()]
  subfolders = [f in all_files if f.is_dir()]
  files_in_subfolders = [f in all_files if f.parent in subfolders]
  
  # move files to root
  for f in files_in_subfolders:
    shutil.copy2(f, target_folder)
  
  # replace references to the subfolder in the .tex file
  with open(tex_file_path, 'r') as texfile:
    filedata = texfile.read()
  
  # Replace the target string
  for sf in subfolders:
    filedata = filedata.replace(sf.as_posix(), '')
  
  # Write the file out again
  with open(tex_file_path, 'w') as texfile:
    texfile.write(filedata)
