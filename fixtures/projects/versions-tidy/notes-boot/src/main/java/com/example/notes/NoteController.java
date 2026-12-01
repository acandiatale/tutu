package com.example.notes;

import com.example.notes.core.NoteArchiveClient;
import com.example.notes.core.NoteIds;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class NoteController {

    private final NoteIds ids;
    private final NoteArchiveClient archive;

    public NoteController(NoteIds ids, NoteArchiveClient archive) {
        this.ids = ids;
        this.archive = archive;
    }

    @GetMapping("/notes/{key}/id")
    public String id(@PathVariable String key) {
        return ids.idOf(key);
    }

    @PostMapping("/notes/{key}/archive")
    public String archive(@PathVariable String key, @RequestBody String text) {
        return archive.archive(key, text);
    }
}
