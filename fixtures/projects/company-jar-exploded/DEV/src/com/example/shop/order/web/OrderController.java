package com.example.shop.order.web;

import javax.servlet.http.HttpServletRequest;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseBody;

import com.example.shop.common.util.Strings;
import com.example.shop.order.service.OrderService;

@Controller
public class OrderController {
    @Autowired
    private OrderService orders;

    @RequestMapping("/order/hello.do")
    @ResponseBody
    public String hello(HttpServletRequest request) {
        return "shop " + Strings.nvl(request.getParameter("who"), "guest");
    }

    @RequestMapping("/order/list.do")
    public String list(Model model) {
        model.addAttribute("orders", orders.recent());
        return "order";
    }
}
