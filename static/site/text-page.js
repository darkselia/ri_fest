{
    const contents = document.querySelector(".document__toc details");
    const narrow = window.matchMedia("(width < 1024px)");
    const updateContents = () => {
        contents.open = !narrow.matches;
    };

    updateContents();
    narrow.addEventListener("change", updateContents);
}
