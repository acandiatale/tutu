package com.example.billing.web;

import javax.servlet.http.HttpServletRequest;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseBody;

import com.example.billing.common.Codes;

@Controller
public class InvoiceController {

    @RequestMapping("/invoice/hello.do")
    @ResponseBody
    public String hello(HttpServletRequest request) {
        return "billing " + Codes.encode(request.getRequestURI());
    }

    @RequestMapping("/invoice/list.do")
    public String list() {
        return "invoice/list";
    }
}
