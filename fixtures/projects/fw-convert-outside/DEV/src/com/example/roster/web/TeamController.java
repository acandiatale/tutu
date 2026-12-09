package com.example.roster.web;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;

/** Plain Spring MVC controller (no framework type): carried. */
@Controller
public class TeamController {

    @RequestMapping("/team/list.do")
    public String list() {
        return "team/team-list";
    }
}
