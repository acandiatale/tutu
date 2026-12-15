package com.example.memo.web;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseBody;

@Controller
public class MemoController {
    @RequestMapping("/memo")
    @ResponseBody
    public String memo() {
        return "memo";
    }
}
