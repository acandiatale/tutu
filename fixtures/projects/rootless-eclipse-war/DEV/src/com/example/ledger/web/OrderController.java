package com.example.ledger.web;

import javax.servlet.http.HttpServletRequest;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseBody;

import com.example.ledger.common.CodeUtil;

@Controller
public class OrderController {

    @RequestMapping("/order/hello.do")
    @ResponseBody
    public String hello(HttpServletRequest request) {
        return "ledger " + CodeUtil.encode(request.getRequestURI());
    }

    @RequestMapping("/order/list.do")
    public String list() {
        return "order/list";
    }
}
