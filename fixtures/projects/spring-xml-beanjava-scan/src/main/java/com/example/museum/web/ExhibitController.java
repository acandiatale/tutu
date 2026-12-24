package com.example.museum.web;

import com.example.museum.exhibit.ExhibitService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.ResponseBody;

/** Found by the scan of the dispatcher's file, which takes controllers only. */
@Controller
public class ExhibitController {

    @Autowired
    private ExhibitService service;

    @GetMapping("/label")
    @ResponseBody
    public String label() {
        return service.label(7);
    }
}
