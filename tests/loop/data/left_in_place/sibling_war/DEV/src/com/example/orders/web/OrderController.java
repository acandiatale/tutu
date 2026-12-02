package com.example.orders.web;

import javax.servlet.http.HttpServletRequest;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseBody;

import com.example.orders.common.CodeUtil;

@Controller
public class OrderController {

    @RequestMapping("/order/hello.do")
    @ResponseBody
    public String hello(HttpServletRequest request) {
        return "orders " + CodeUtil.encode(request.getRequestURI());
    }

    @RequestMapping("/order/list.do")
    public String list() {
        return "order/list";
    }
}
