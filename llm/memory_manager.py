from pathlib import Path

MEMORY_DIR = Path(__file__).parent / "memory"

class MemoryManager:
    def __init__(self):
        self.memory = None
    
    
    def load_memories(self) -> None:
        """
        Loads all memories in the memory directory
        """
        self.memory = [f.stem for f in MEMORY_DIR.glob("*.md")]
    
    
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