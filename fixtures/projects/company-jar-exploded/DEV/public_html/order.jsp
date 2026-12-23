<%@ page contentType="text/html; charset=UTF-8" %>
<%@ taglib prefix="c" uri="http://java.sun.com/jsp/jstl/core" %>
<html><body><ul><c:forEach var="o" items="${orders}"><li>${o}</li></c:forEach></ul></body></html>
