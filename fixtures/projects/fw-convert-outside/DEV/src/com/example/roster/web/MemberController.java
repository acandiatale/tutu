package com.example.roster.web;

import javax.servlet.http.HttpServletRequest;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseBody;

import com.example.roster.service.MemberService;
import com.example.roster.util.NameUtil;

/** Plain Spring MVC controller (no framework type): carried. */
@Controller
public class MemberController {

    @Autowired
    private MemberService memberService;

    @RequestMapping("/member/hello.do")
    @ResponseBody
    public String hello(HttpServletRequest request) {
        return "roster " + NameUtil.display(request.getParameter("name")) + " of " + memberService.title();
    }

    @RequestMapping("/member/list.do")
    public String list() {
        return "member/member-list";
    }
}
