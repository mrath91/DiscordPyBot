from pathlib import Path
import yaml


MEMORY_DIR = Path(__file__).parent / "memory"


class User:
    def __init__(self, data):
        self.chat_history = data.get("chat_history", [])
        self.general_memory = data.get("general_memory", "")
    

class MemoryManager:
    def __init__(self):
        self.memory = []
    
    
    def load_memories(self) -> None:
        """
        Loads all memories in the memory directory
        """
        self.memory = [f.stem for f in MEMORY_DIR.glob("*.md")]
        
        for file in MEMORY_DIR.glob("*.yaml"):
            print(f"found yaml file {file}")
            try:
                with open(file, "r") as f:
                    data = yaml.safe_load(f)
                    user_data = User(data)
                    self.memory.append({file: user_data})
            except FileNotFoundError as fe:
                print(f"could not find file associated with {file}")
            
            except Exception as e:
                print(f"Could not load {file}: {e}")
                
    
    
    @staticmethod
    def write_memory(filename: str, entry: str) -> None:
        """
        Writes a memory to the memory directory
        """
        with open (f"{MEMORY_DIR}/{filename}.md", "w", encoding="utf-8") as f:
            f.write(entry)
            
    
if __name__=="__main__":
    memory = MemoryManager()
    memory.load_memories()

    print(memory.memory)
    
    print("writing memory")
    memory.write_memory("punkie_brewstir", "hello")
    memory.load_memories()  
    
    
    print(memory.memory)  